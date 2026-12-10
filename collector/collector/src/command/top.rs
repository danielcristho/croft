//! Live table of the processes in a dataset's newest poll.

mod history;
mod input;
mod view;

use std::{
    fs::File,
    io::{IsTerminal, Read, Seek, SeekFrom, Write},
    path::Path,
    thread,
    time::{Duration, Instant},
};

use anyhow::Context;
use ratatui::{
    DefaultTerminal, Frame,
    crossterm::event::{self, Event},
    widgets::Paragraph,
};

use self::{
    history::History,
    input::{Key, Scroll},
    view::Style,
};
use crate::{
    cli::TopArgs,
    pipeline::{
        dataset::now_unix_ms,
        rows::{self, Line, Row},
    },
    runtime::{
        ansi::{WHEEL_AS_ARROWS, WHEEL_OFF},
        signals,
    },
};

// Consts for the number of bytes to read from the end of the dataset file, the time window for a poll, and the number of top syscalls to display.
const TAIL_BYTES: u64 = 4 * 1024 * 1024;
const POLL_SPREAD_MS: u64 = 1_000;
const NO_COLOR_ENV: &str = "NO_COLOR";
const WAKE: Duration = Duration::from_millis(200);

// execute runs the top command: a scrolling view on a terminal, plain frames every interval seconds otherwise.
pub fn execute(args: &TopArgs) -> anyhow::Result<()> {
    let path = &args.dataset.dataset;
    let style =
        Style::new(std::io::stdout().is_terminal() && std::env::var_os(NO_COLOR_ENV).is_none());
    let cores = thread::available_parallelism().map_or(1, |cores| cores.get());
    if args.once {
        let poll = newest_poll(read_tail(path)?);
        print!(
            "{}",
            view::render(&style, path, &poll, now_unix_ms() as u64, cores)
        );
        return Ok(());
    }
    if std::io::stdout().is_terminal() {
        return interactive(args, &style, cores);
    }
    let mut stdout = std::io::stdout();
    loop {
        let poll = newest_poll(read_tail(path)?);
        let frame = view::render(&style, path, &poll, now_unix_ms() as u64, cores);
        writeln!(stdout, "{frame}")?;
        stdout.flush()?;
        thread::sleep(Duration::from_secs(args.interval));
    }
}

// interactive reads the dataset every interval and redraws until q; ratatui writes only the cells that changed.
fn interactive(args: &TopArgs, style: &Style, cores: usize) -> anyhow::Result<()> {
    let path = &args.dataset.dataset;
    let interval = Duration::from_secs(args.interval);
    let mut snapshot = Snapshot::read(path)?;
    let mut next_read = Instant::now() + interval;
    let mut scroll = Scroll::default();
    let mut screen = Screen::enter()?;
    loop {
        if Instant::now() >= next_read {
            snapshot = Snapshot::read(path)?;
            next_read = Instant::now() + interval;
        }
        let mut visible = 0;
        screen.terminal.draw(|frame| {
            visible = draw(frame, style, path, &snapshot, cores, &mut scroll);
        })?;
        let wait = WAKE.min(next_read.saturating_duration_since(Instant::now()));
        if !event::poll(wait)? {
            continue;
        }
        if let Event::Key(press) = event::read()? {
            match input::key(press) {
                Some(Key::Quit) => return Ok(()),
                Some(key) => scroll.apply(key, snapshot.poll.len(), visible),
                None => {}
            }
        }
    }
}

// draw fits the scroll to the frame's height, renders the window, and returns how many rows it shows.
fn draw(
    frame: &mut Frame,
    style: &Style,
    path: &Path,
    snapshot: &Snapshot,
    cores: usize,
    scroll: &mut Scroll,
) -> usize {
    let visible = view::visible_rows(frame.area().height as usize);
    scroll.fit(snapshot.poll.len(), visible);
    let lines = view::window_lines(
        path,
        &snapshot.poll,
        &snapshot.history,
        now_unix_ms() as u64,
        cores,
        scroll.offset(),
        visible,
    );
    frame.render_widget(Paragraph::new(style.tui_lines(&lines)), frame.area());
    visible
}

// Screen holds the terminal in raw mode on the alternate screen while top runs, and gives it back on any exit.
struct Screen {
    terminal: DefaultTerminal,
}

impl Screen {
    fn enter() -> anyhow::Result<Self> {
        save_terminal();
        let terminal = ratatui::try_init().context("open the terminal")?;
        signals::alternate_screen(true);
        print!("{WHEEL_AS_ARROWS}");
        std::io::stdout().flush()?;
        Ok(Self { terminal })
    }
}

impl Drop for Screen {
    fn drop(&mut self) {
        print!("{WHEEL_OFF}");
        let _ = std::io::stdout().flush();
        ratatui::restore();
        signals::alternate_screen(false);
    }
}

// save_terminal hands the shell's settings to the signal handler, so SIGTERM leaves no raw terminal behind.
fn save_terminal() {
    // SAFETY: termios is plain data, filled by tcgetattr before use.
    unsafe {
        let mut settings: libc::termios = std::mem::zeroed();
        if libc::tcgetattr(libc::STDIN_FILENO, &mut settings) == 0 {
            signals::saved_terminal(settings);
        }
    }
}

// Snapshot is one read of the dataset: the newest poll for the table, and the minute before it for the sparklines.
struct Snapshot {
    poll: Vec<Row>,
    history: History,
}

impl Snapshot {
    fn read(path: &Path) -> anyhow::Result<Self> {
        Ok(Self::from_rows(read_tail(path)?))
    }

    fn from_rows(rows: Vec<Row>) -> Self {
        let history = History::from_rows(&rows);
        Self {
            poll: newest_poll(rows),
            history,
        }
    }
}

// read_tail reads the last TAIL_BYTES of the dataset file and returns the rows it contains.
fn read_tail(path: &Path) -> anyhow::Result<Vec<Row>> {
    let mut file = File::open(path).with_context(|| format!("open {}", path.display()))?;
    let start = file.metadata()?.len().saturating_sub(TAIL_BYTES);
    file.seek(SeekFrom::Start(start))?;
    let mut bytes = Vec::new();
    file.read_to_end(&mut bytes)?;
    let text = String::from_utf8_lossy(&bytes);
    let lines = text.lines().skip(usize::from(start > 0));
    Ok(lines
        .filter_map(|line| match rows::parse(line) {
            Line::Row(row) => Some(*row),
            Line::Blank | Line::Unreadable => None,
        })
        .collect())
}

// newest_poll keeps the rows written by the last poll, busiest CPU first.
fn newest_poll(rows: Vec<Row>) -> Vec<Row> {
    let Some(newest) = rows.iter().map(|row| row.unix_ms).max() else {
        return rows;
    };
    let mut poll: Vec<Row> = rows
        .into_iter()
        .filter(|row| row.unix_ms + POLL_SPREAD_MS > newest)
        .collect();
    poll.sort_by(|a, b| cpu(b).total_cmp(&cpu(a)));
    poll
}

fn cpu(row: &Row) -> f64 {
    row.usage.cpu_cores.unwrap_or(0.0)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::inspect::resources::ProcessUsage;

    fn row(unix_ms: u64, tgid: u32, cpu_cores: f64) -> Row {
        Row {
            unix_ms,
            tgid,
            process: Default::default(),
            workload: "no-gpu".into(),
            usage: ProcessUsage {
                cpu_cores: Some(cpu_cores),
                ..ProcessUsage::default()
            },
            cgroup_usage: None,
            syscalls: Vec::new(),
            label: None,
        }
    }

    #[test]
    fn newest_poll_drops_older_polls_and_sorts_by_cpu() {
        let rows = vec![row(1_000, 1, 3.0), row(3_000, 2, 0.5), row(3_020, 3, 1.5)];
        let tgids: Vec<u32> = newest_poll(rows).iter().map(|row| row.tgid).collect();
        assert_eq!(tgids, [3, 2]);
    }

    #[test]
    fn draw_fits_the_rows_between_header_and_footer() {
        let rows: Vec<Row> = (0..10).map(|tgid| row(3_000, tgid, 0.1)).collect();
        let snapshot = Snapshot::from_rows(rows);
        let mut terminal =
            ratatui::Terminal::new(ratatui::backend::TestBackend::new(80, 8)).unwrap();
        let mut scroll = Scroll::default();
        scroll.apply(Key::End, snapshot.poll.len(), 3);
        let mut visible = 0;
        terminal
            .draw(|frame| {
                visible = draw(
                    frame,
                    &Style::new(false),
                    Path::new("d"),
                    &snapshot,
                    4,
                    &mut scroll,
                )
            })
            .unwrap();
        let screen = terminal.backend().buffer().clone();
        let line = |y: u16| {
            (0..screen.area.width)
                .map(|x| screen[(x, y)].symbol().to_string())
                .collect::<String>()
        };
        assert_eq!(visible, 3);
        assert!(line(3).contains("CPU 60S"));
        assert!(line(4).contains('█'));
        assert!(line(7).trim_end().ends_with("8-10 of 10"));
    }
}
