//! CPU of each process over the last minute, from the rows croft top already reads.

use std::collections::HashMap;

use crate::pipeline::rows::Row;

pub const CELLS: usize = 15;
const BUCKET_MS: u64 = 4_000;
const FULL_SCALE_MIN: f64 = 0.1;
const GLYPHS: [char; 8] = ['▁', '▂', '▃', '▄', '▅', '▆', '▇', '█'];

type Series = [Option<f64>; CELLS];

pub struct History(HashMap<u32, Series>);

impl History {
    // from_rows keeps each bucket's highest CPU, so a short burst still shows.
    pub fn from_rows(rows: &[Row]) -> Self {
        let newest = rows.iter().map(bucket).max().unwrap_or(0);
        let mut processes: HashMap<u32, Series> = HashMap::new();
        for row in rows {
            let age = (newest - bucket(row)) as usize;
            let Some(cpu) = row.usage.cpu_cores.filter(|_| age < CELLS) else {
                continue;
            };
            let cell = &mut processes.entry(row.tgid).or_default()[CELLS - 1 - age];
            *cell = Some(cell.map_or(cpu, |seen| seen.max(cpu)));
        }
        Self(processes)
    }

    // sparkline draws a process oldest first, blank where no poll saw it.
    pub fn sparkline(&self, tgid: u32) -> String {
        let series = self.0.get(&tgid).copied().unwrap_or_default();
        let top = series
            .iter()
            .flatten()
            .fold(FULL_SCALE_MIN, |top, cpu| top.max(*cpu));
        series
            .iter()
            .map(|cpu| cpu.map_or(' ', |cpu| glyph(cpu / top)))
            .collect()
    }
}

fn bucket(row: &Row) -> u64 {
    row.unix_ms / BUCKET_MS
}

fn glyph(fraction: f64) -> char {
    let last = GLYPHS.len() - 1;
    GLYPHS[((fraction.clamp(0.0, 1.0) * last as f64).round() as usize).min(last)]
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::inspect::resources::ProcessUsage;

    fn row(unix_ms: u64, tgid: u32, cpu_cores: Option<f64>) -> Row {
        Row {
            unix_ms,
            tgid,
            process: Default::default(),
            workload: "no-gpu".into(),
            usage: ProcessUsage {
                cpu_cores,
                ..ProcessUsage::default()
            },
            cgroup_usage: None,
            syscalls: Vec::new(),
            label: None,
        }
    }

    #[test]
    fn sparkline_runs_oldest_to_newest_and_keeps_the_peak_of_a_bucket() {
        let history = History::from_rows(&[
            row(100_000, 7, Some(1.0)),
            row(104_000, 7, Some(0.0)),
            row(106_000, 7, Some(2.0)),
        ]);
        assert_eq!(history.sparkline(7), format!("{}▅█", " ".repeat(13)));
    }

    #[test]
    fn samples_older_than_a_minute_and_missing_cpu_stay_blank() {
        let history = History::from_rows(&[
            row(100_000, 7, Some(9.0)),
            row(160_000, 7, None),
            row(160_000, 8, Some(1.0)),
        ]);
        assert_eq!(history.sparkline(7), " ".repeat(CELLS));
        assert_eq!(history.sparkline(404), " ".repeat(CELLS));
    }

    #[test]
    fn a_nearly_idle_process_stays_low() {
        let history = History::from_rows(&[row(100_000, 7, Some(0.01))]);
        assert!(history.sparkline(7).ends_with('▂'));
    }
}
