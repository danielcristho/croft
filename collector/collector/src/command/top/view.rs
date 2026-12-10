//! Frame of croft top: title bar, meters, and the process table, coloured like htop when drawn on a terminal.

use std::path::Path;

use ratatui::{
    style::{Color, Modifier, Style as TuiStyle},
    text::Line,
};

use super::history::{self, History};
use crate::{
    pipeline::rows::Row,
    runtime::ansi::{
        BAR_HEADER, BAR_TITLE, BOLD, BOLD_BLUE, BOLD_GREEN, BOLD_MAGENTA, BOLD_YELLOW, CYAN,
        DIM_GREY, GREEN, GREY, RED, RESET, YELLOW,
    },
};

// Constants for the top command's layout and thresholds.
const TOP_SYSCALLS: usize = 3;
const SHORT_ID_LEN: usize = 12;
const COMM_LEN: usize = 15;
const MIB: f64 = 1024.0 * 1024.0;
const GIB: f64 = 1024.0 * MIB;
const METER_CELLS: usize = 40;
const CPU_CELLS: usize = 10;
const CPU_HIGH: f64 = 0.9;
const CPU_MID: f64 = 0.5;
const CPU_IDLE: f64 = 0.05;
const STALE_MS: u64 = 4_000;
const THROTTLED_HIGH: f64 = 20.0;
const THROTTLED_MID: f64 = 5.0;
const PSI_HIGH: f64 = 10.0;
const PSI_MID: f64 = 2.0;
const HEAD_LINES: usize = 4;
const FOOT_LINES: usize = 1;

pub struct Style {
    color: bool,
}

impl Style {
    pub fn new(color: bool) -> Self {
        Self { color }
    }

    fn paint(&self, code: &str, text: &str) -> String {
        if self.color {
            format!("{code}{text}{RESET}")
        } else {
            text.to_string()
        }
    }

    // tui gives a tone ratatui's style, as ansi() gives it an escape code; without colour every tone is plain.
    fn tui(&self, tone: Tone) -> TuiStyle {
        let plain = TuiStyle::default();
        if !self.color {
            return plain;
        }
        let bold = plain.add_modifier(Modifier::BOLD);
        match tone {
            Tone::Plain => plain,
            Tone::Bold => bold,
            Tone::Tgid => bold.fg(Color::Magenta),
            Tone::Muted => plain.fg(Color::DarkGray),
            Tone::Idle => plain.fg(Color::DarkGray).add_modifier(Modifier::DIM),
            Tone::Green => plain.fg(Color::Green),
            Tone::Yellow => plain.fg(Color::Yellow),
            Tone::Red => plain.fg(Color::Red),
            Tone::Syscall => plain.fg(Color::Cyan),
            Tone::GpuOnset => bold.fg(Color::Green),
            Tone::GpuHeld => bold.fg(Color::Yellow),
            Tone::NoGpu => bold.fg(Color::Blue),
            Tone::TitleBar => bold.fg(Color::Black).bg(Color::Cyan),
            Tone::HeaderBar => bold.fg(Color::Black).bg(Color::Green),
        }
    }

    // tui_lines turns the frame's lines into ratatui's, borrowing their text.
    pub fn tui_lines<'a>(&self, lines: &'a [Vec<Span>]) -> Vec<Line<'a>> {
        lines
            .iter()
            .map(|spans| {
                Line::from(
                    spans
                        .iter()
                        .map(|span| {
                            ratatui::text::Span::styled(span.text.as_str(), self.tui(span.tone))
                        })
                        .collect::<Vec<_>>(),
                )
            })
            .collect()
    }
}

// Tone names what a piece of text means; ansi() and the terminal view each turn it into their own colour.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Tone {
    Plain,
    Bold,
    Tgid,
    Muted,
    Idle,
    Green,
    Yellow,
    Red,
    Syscall,
    GpuOnset,
    GpuHeld,
    NoGpu,
    TitleBar,
    HeaderBar,
}

#[derive(Debug, PartialEq)]
pub struct Span {
    pub text: String,
    pub tone: Tone,
}

impl Span {
    fn new(text: impl Into<String>, tone: Tone) -> Self {
        Self {
            text: text.into(),
            tone,
        }
    }
}

enum Align {
    Left,
    Right,
}

struct Column {
    title: &'static str,
    width: usize,
    align: Align,
}

// The sparkline follows the CPU column, so an 80-column terminal still shows it.
const HISTORY_AT: usize = 5;
const HISTORY: Column = Column {
    title: "CPU 60S",
    width: history::CELLS,
    align: Align::Left,
};

const COLUMNS: [Column; 8] = [
    Column {
        title: "TGID",
        width: 8,
        align: Align::Right,
    },
    Column {
        title: "COMM",
        width: COMM_LEN,
        align: Align::Left,
    },
    Column {
        title: "CONTAINER",
        width: SHORT_ID_LEN,
        align: Align::Left,
    },
    Column {
        title: "WORKLOAD",
        width: 9,
        align: Align::Left,
    },
    Column {
        title: "CPU",
        width: 5 + 1 + CPU_CELLS,
        align: Align::Left,
    },
    Column {
        title: "RSS_MIB",
        width: 7,
        align: Align::Right,
    },
    Column {
        title: "THROT%",
        width: 6,
        align: Align::Right,
    },
    Column {
        title: "PSI%",
        width: 5,
        align: Align::Right,
    },
];

// render builds the frame of croft top, with a title bar, meters, and a table of processes.
pub fn render(style: &Style, path: &Path, poll: &[Row], now_ms: u64, cores: usize) -> String {
    // let mut lines = head(path, poll, now_ms, cores);
    let mut lines = head(path, poll, None, now_ms, cores);
    lines.extend(poll.iter().map(|row| row_spans(row, None)));
    lines
        .iter()
        .map(|spans| paint_spans(style, spans) + "\n")
        .collect()
}

// visible_rows returns how many process rows fit under the header and above the footer.
pub fn visible_rows(height: usize) -> usize {
    height.saturating_sub(HEAD_LINES + FOOT_LINES)
}

// window_lines keeps the header in place and shows the rows from offset, with the keys in the footer.
pub fn window_lines(
    path: &Path,
    poll: &[Row],
    history: &History,
    now_ms: u64,
    cores: usize,
    offset: usize,
    visible: usize,
) -> Vec<Vec<Span>> {
    let shown = &poll[offset.min(poll.len())..(offset + visible).min(poll.len())];
    let mut lines = head(path, poll, Some(history), now_ms, cores);
    lines.extend(shown.iter().map(|row| row_spans(row, Some(history))));
    lines.push(footer(offset, shown.len(), poll.len()));
    lines
}

// head holds the HEAD_LINES lines above the rows: title, meters, a gap, and the column titles.
fn head(
    path: &Path,
    poll: &[Row],
    history: Option<&History>,
    now_ms: u64,
    cores: usize,
) -> Vec<Vec<Span>> {
    vec![
        title(path, poll, now_ms),
        meters(poll, cores),
        Vec::new(),
        header(history),
    ]
}

// title shows the path, number of processes, and age of the newest row, in red if stale.
fn title(path: &Path, poll: &[Row], now_ms: u64) -> Vec<Span> {
    let age = match poll.first() {
        None => Span::new("no rows", Tone::Red),
        Some(row) => {
            let age_ms = now_ms.saturating_sub(row.unix_ms);
            let tone = if age_ms > STALE_MS {
                Tone::Red
            } else {
                Tone::Green
            };
            Span::new(format!("newest row {}s ago", age_ms / 1000), tone)
        }
    };
    vec![
        Span::new(" croft top ", Tone::TitleBar),
        Span::new(" ", Tone::Plain),
        Span::new(path.display().to_string(), Tone::Muted),
        Span::new("  ", Tone::Plain),
        Span::new(poll.len().to_string(), Tone::Bold),
        Span::new(" processes  ", Tone::Plain),
        age,
    ]
}

// meters sums the poll like htop's header: CPU against the host's cores, memory, and processes per workload.
fn meters(poll: &[Row], cores: usize) -> Vec<Span> {
    let cpu: f64 = poll
        .iter()
        .map(|row| row.usage.cpu_cores.unwrap_or(0.0))
        .sum();
    let rss: f64 = poll
        .iter()
        .map(|row| row.usage.rss_bytes.unwrap_or(0) as f64)
        .sum();
    let count = |workload: &str| poll.iter().filter(|row| row.workload == workload).count();
    let mut spans = vec![Span::new("CPU [", Tone::Bold)];
    spans.extend(bar_spans(cpu / cores.max(1) as f64, METER_CELLS));
    spans.extend([
        Span::new("]", Tone::Bold),
        Span::new(" ", Tone::Plain),
        Span::new(format!("{cpu:.2}"), Tone::Bold),
        Span::new(format!(" / {cores} cores   "), Tone::Plain),
        Span::new("RSS", Tone::Bold),
        Span::new(format!(" {:.1} GiB   ", rss / GIB), Tone::Plain),
        Span::new("gpu-onset", Tone::GpuOnset),
        Span::new(format!(" {}  ", count("gpu-onset")), Tone::Plain),
        Span::new("gpu-held", Tone::GpuHeld),
        Span::new(format!(" {}  ", count("gpu-held")), Tone::Plain),
        Span::new("no-gpu", Tone::NoGpu),
        Span::new(format!(" {}", count("no-gpu")), Tone::Plain),
    ]);
    spans
}

// bar_spans fills cells by fraction; each cell takes the tone of its position, green to red.
fn bar_spans(fraction: f64, cells: usize) -> Vec<Span> {
    let filled = ((fraction.clamp(0.0, 1.0) * cells as f64).round() as usize).min(cells);
    (0..cells)
        .map(|cell| {
            if cell >= filled {
                return Span::new("·", Tone::Idle);
            }
            let position = cell as f64 / cells as f64;
            let tone = if position >= 0.8 {
                Tone::Red
            } else if position >= 0.5 {
                Tone::Yellow
            } else {
                Tone::Green
            };
            Span::new("|", tone)
        })
        .collect()
}

// header shows the column titles, with the rightmost column showing the top syscalls per second.
fn header(history: Option<&History>) -> Vec<Span> {
    let mut titles: Vec<String> = COLUMNS
        .iter()
        .map(|column| pad(column.title, column))
        .collect();
    if history.is_some() {
        titles.insert(HISTORY_AT, pad(HISTORY.title, &HISTORY));
    }
    vec![Span::new(
        format!("{}  {:<24}", titles.join(" "), "TOP SYSCALLS/S"),
        Tone::HeaderBar,
    )]
}

// row_spans lays a row's cells out on one line, the sparkline only with a history, and the top syscalls after a wider gap.
fn row_spans(row: &Row, history: Option<&History>) -> Vec<Span> {
    let mut cells = cells(row);
    let syscalls = cells.pop().unwrap_or_default();
    if let Some(history) = history {
        let sparkline = history.sparkline(row.tgid);
        cells.insert(HISTORY_AT, vec![Span::new(sparkline, Tone::Green)]);
    }
    let mut spans = Vec::new();
    for (index, cell) in cells.into_iter().enumerate() {
        if index > 0 {
            spans.push(Span::new(" ", Tone::Plain));
        }
        spans.extend(cell);
    }
    spans.push(Span::new("  ", Tone::Plain));
    spans.extend(syscalls);
    spans
}

// footer names the keys and which rows are on screen.
fn footer(offset: usize, shown: usize, total: usize) -> Vec<Span> {
    let (first, last) = if shown == 0 {
        (0, 0)
    } else {
        (offset + 1, offset + shown)
    };
    vec![Span::new(
        format!("q quit  arrows, PgUp, PgDn, Home, End scroll  {first}-{last} of {total}"),
        Tone::Muted,
    )]
}

// cells holds a row's text and tones, one entry per column and a last one for the top syscalls, padded but not coloured.
pub fn cells(row: &Row) -> Vec<Vec<Span>> {
    let cgroup = row.cgroup_usage.as_ref();
    let cpu = row.usage.cpu_cores;
    let throttled = cgroup
        .and_then(|usage| usage.cpu_throttled_fraction)
        .map(|fraction| fraction * 100.0);
    let pressure = cgroup.and_then(|usage| usage.cpu_pressure_avg10);
    let mut cpu_cell = vec![
        Span::new(
            format!("{:>5}", number(cpu, 2)),
            level(cpu, CPU_HIGH, CPU_MID, CPU_IDLE),
        ),
        Span::new(" ", Tone::Plain),
    ];
    cpu_cell.extend(bar_spans(cpu.unwrap_or(0.0), CPU_CELLS));
    vec![
        vec![Span::new(
            pad(&row.tgid.to_string(), &COLUMNS[0]),
            Tone::Tgid,
        )],
        vec![Span::new(
            pad(row.process.comm.as_deref().unwrap_or("?"), &COLUMNS[1]),
            Tone::Bold,
        )],
        vec![Span::new(
            pad(
                row.process.container_id.as_deref().unwrap_or("-"),
                &COLUMNS[2],
            ),
            Tone::Muted,
        )],
        vec![Span::new(
            pad(&row.workload, &COLUMNS[3]),
            workload_tone(&row.workload),
        )],
        cpu_cell,
        vec![Span::new(
            pad(
                &number(row.usage.rss_bytes.map(|bytes| bytes as f64 / MIB), 0),
                &COLUMNS[5],
            ),
            Tone::Plain,
        )],
        vec![Span::new(
            pad(&number(throttled, 0), &COLUMNS[6]),
            level(throttled, THROTTLED_HIGH, THROTTLED_MID, 0.0),
        )],
        vec![Span::new(
            pad(&number(pressure, 1), &COLUMNS[7]),
            level(pressure, PSI_HIGH, PSI_MID, 0.0),
        )],
        syscall_spans(row),
    ]
}

// ansi maps a tone to its escape code; plain text is written as is.
fn ansi(tone: Tone) -> Option<&'static str> {
    match tone {
        Tone::Plain => None,
        Tone::Bold => Some(BOLD),
        Tone::Tgid => Some(BOLD_MAGENTA),
        Tone::Muted => Some(GREY),
        Tone::Idle => Some(DIM_GREY),
        Tone::Green => Some(GREEN),
        Tone::Yellow => Some(YELLOW),
        Tone::Red => Some(RED),
        Tone::Syscall => Some(CYAN),
        Tone::GpuOnset => Some(BOLD_GREEN),
        Tone::GpuHeld => Some(BOLD_YELLOW),
        Tone::NoGpu => Some(BOLD_BLUE),
        Tone::TitleBar => Some(BAR_TITLE),
        Tone::HeaderBar => Some(BAR_HEADER),
    }
}

fn paint_spans(style: &Style, spans: &[Span]) -> String {
    spans
        .iter()
        .map(|span| match ansi(span.tone) {
            Some(code) => style.paint(code, &span.text),
            None => span.text.clone(),
        })
        .collect()
}

// workload_tone picks a tone for the workload column, to match the meters.
fn workload_tone(workload: &str) -> Tone {
    match workload {
        "gpu-onset" => Tone::GpuOnset,
        "gpu-held" => Tone::GpuHeld,
        "no-gpu" => Tone::NoGpu,
        _ => Tone::Bold,
    }
}

// level picks red at or above high, yellow at or above mid, green above idle, and idle for idle or missing values.
fn level(value: Option<f64>, high: f64, mid: f64, idle: f64) -> Tone {
    match value {
        Some(v) if v >= high => Tone::Red,
        Some(v) if v >= mid => Tone::Yellow,
        Some(v) if v > idle => Tone::Green,
        _ => Tone::Idle,
    }
}

// syscall_spans shows the top syscalls per second, up to a limit, with the syscall name in cyan and the rate in plain text.
fn syscall_spans(row: &Row) -> Vec<Span> {
    let mut spans = Vec::new();
    for (index, rate) in row.syscalls.iter().take(TOP_SYSCALLS).enumerate() {
        if index > 0 {
            spans.push(Span::new(" ", Tone::Plain));
        }
        spans.push(Span::new(format!("{}:", rate.name), Tone::Syscall));
        spans.push(Span::new(format!("{:.0}", rate.rate_per_sec), Tone::Plain));
    }
    spans
}

// pad truncates and aligns plain text before it is painted, so colour codes never count toward the width.
fn pad(text: &str, column: &Column) -> String {
    let text = truncate(text, column.width);
    match column.align {
        Align::Left => format!("{text:<width$}", width = column.width),
        Align::Right => format!("{text:>width$}", width = column.width),
    }
}

// number formats a floating point value to a string with the given number of decimal places, or "-" if missing.
fn number(value: Option<f64>, decimals: usize) -> String {
    value.map_or_else(|| "-".to_string(), |v| format!("{v:.decimals$}"))
}

// truncate returns a slice of the text up to the given width in characters, or the whole text if shorter.
fn truncate(text: &str, width: usize) -> &str {
    text.char_indices()
        .nth(width)
        .map_or(text, |(end, _)| &text[..end])
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::inspect::resources::ProcessUsage;

    fn row(workload: &str, cpu_cores: f64) -> Row {
        Row {
            unix_ms: 10_000,
            tgid: 7,
            process: Default::default(),
            workload: workload.into(),
            usage: ProcessUsage {
                cpu_cores: Some(cpu_cores),
                ..ProcessUsage::default()
            },
            cgroup_usage: None,
            syscalls: Vec::new(),
            label: None,
        }
    }

    fn window(rows: &[Row], offset: usize, visible: usize) -> String {
        let history = History::from_rows(rows);
        window_lines(Path::new("d"), rows, &history, 10_000, 4, offset, visible)
            .iter()
            .map(|spans| paint_spans(&Style::new(false), spans))
            .collect::<Vec<_>>()
            .join("\n")
    }

    #[test]
    fn window_keeps_the_header_and_fits_the_height() {
        let mut rows: Vec<Row> = (0..10).map(|_| row("no-gpu", 0.1)).collect();
        rows[3].tgid = 333;
        let height = 8;
        let frame = window(&rows, 3, visible_rows(height));
        let lines: Vec<&str> = frame.lines().collect();
        assert_eq!(lines.len(), height);
        assert!(lines[3].contains("TGID"));
        assert!(lines[4].contains("333"));
        assert!(lines[7].ends_with("4-6 of 10"));
    }

    #[test]
    fn window_without_rows_shows_none() {
        assert!(window(&[], 5, 3).ends_with("0-0 of 0"));
    }

    #[test]
    fn plain_frames_carry_no_escape_codes() {
        let frame = render(
            &Style::new(false),
            Path::new("d.jsonl"),
            &[row("gpu-held", 0.5)],
            10_500,
            4,
        );
        assert!(!frame.contains('\x1b'));
        assert!(frame.contains("gpu-held"));
    }

    #[test]
    fn coloured_rows_keep_the_plain_column_layout() {
        let rows = [row("no-gpu", 0.95)];
        let plain = render(&Style::new(false), Path::new("d"), &rows, 10_000, 4);
        let coloured = render(&Style::new(true), Path::new("d"), &rows, 10_000, 4);
        let strip = |text: &str| {
            let mut out = String::new();
            let mut escape = false;
            for c in text.chars() {
                match (escape, c) {
                    (false, '\x1b') => escape = true,
                    (true, 'm') => escape = false,
                    (false, _) => out.push(c),
                    _ => {}
                }
            }
            out
        };
        assert_eq!(strip(&coloured), plain);
        assert!(coloured.contains(&format!("{BOLD_BLUE}no-gpu")));
    }

    #[test]
    fn levels_follow_the_thresholds() {
        for (value, tone) in [
            (Some(0.95), Tone::Red),
            (Some(0.6), Tone::Yellow),
            (Some(0.2), Tone::Green),
            (Some(0.0), Tone::Idle),
            (None, Tone::Idle),
        ] {
            assert_eq!(level(value, CPU_HIGH, CPU_MID, CPU_IDLE), tone, "{value:?}");
        }
    }

    #[test]
    fn cells_carry_a_column_each_and_the_syscalls_last() {
        let cells = cells(&row("gpu-held", 0.95));
        assert_eq!(cells.len(), COLUMNS.len() + 1);
        assert_eq!(cells[3][0].tone, Tone::GpuHeld);
        assert_eq!(cells[4][0], Span::new(" 0.95", Tone::Red));
        assert!(cells.last().unwrap().is_empty());
    }

    #[test]
    fn bars_fill_by_fraction() {
        let bar = |fraction| paint_spans(&Style::new(false), &bar_spans(fraction, 4));
        assert_eq!(bar(0.5), "||··");
        assert_eq!(bar(2.0), "||||");
        assert_eq!(bar(-1.0), "····");
    }

    #[test]
    fn missing_values_render_as_dashes() {
        assert_eq!(number(None, 2), "-");
        assert_eq!(number(Some(1.234), 2), "1.23");
        assert_eq!(truncate("0123456789abcdef", SHORT_ID_LEN), "0123456789ab");
        assert_eq!(truncate("short", SHORT_ID_LEN), "short");
    }
}
