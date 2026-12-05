use ratatui::crossterm::event::{KeyCode, KeyEvent, KeyEventKind, KeyModifiers};

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Key {
    Quit,
    Up,
    Down,
    PageUp,
    PageDown,
    Home,
    End,
}

// key maps a key press to what it does; raw mode turns Ctrl-C into a key, so it quits here.
pub fn key(event: KeyEvent) -> Option<Key> {
    if event.kind != KeyEventKind::Press {
        return None;
    }
    if event.modifiers.contains(KeyModifiers::CONTROL) {
        return (event.code == KeyCode::Char('c')).then_some(Key::Quit);
    }
    Some(match event.code {
        KeyCode::Char('q' | 'Q') => Key::Quit,
        KeyCode::Up | KeyCode::Char('k') => Key::Up,
        KeyCode::Down | KeyCode::Char('j') => Key::Down,
        KeyCode::PageUp | KeyCode::Char('b') => Key::PageUp,
        KeyCode::PageDown | KeyCode::Char(' ' | 'f') => Key::PageDown,
        KeyCode::Home | KeyCode::Char('g') => Key::Home,
        KeyCode::End | KeyCode::Char('G') => Key::End,
        _ => return None,
    })
}

// Scroll is the first process row on screen, kept inside the rows of the current poll.
#[derive(Default)]
pub struct Scroll {
    offset: usize,
}

impl Scroll {
    pub fn offset(&self) -> usize {
        self.offset
    }

    pub fn fit(&mut self, rows: usize, visible: usize) {
        self.offset = self.offset.min(rows.saturating_sub(visible));
    }

    pub fn apply(&mut self, key: Key, rows: usize, visible: usize) {
        self.offset = match key {
            Key::Up => self.offset.saturating_sub(1),
            Key::Down => self.offset + 1,
            Key::PageUp => self.offset.saturating_sub(visible),
            Key::PageDown => self.offset + visible,
            Key::Home => 0,
            Key::End => rows,
            Key::Quit => self.offset,
        };
        self.fit(rows, visible);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keys_map_letters_and_named_keys() {
        let press = |code| key(KeyEvent::new(code, KeyModifiers::NONE));
        assert_eq!(press(KeyCode::Char('q')), Some(Key::Quit));
        assert_eq!(press(KeyCode::Up), Some(Key::Up));
        assert_eq!(press(KeyCode::Char('j')), Some(Key::Down));
        assert_eq!(press(KeyCode::PageDown), Some(Key::PageDown));
        assert_eq!(press(KeyCode::Char('G')), Some(Key::End));
        assert_eq!(press(KeyCode::Char('x')), None);
    }

    #[test]
    fn ctrl_c_quits_and_releases_do_nothing() {
        assert_eq!(
            key(KeyEvent::new(KeyCode::Char('c'), KeyModifiers::CONTROL)),
            Some(Key::Quit)
        );
        assert_eq!(
            key(KeyEvent::new(KeyCode::Char('j'), KeyModifiers::CONTROL)),
            None
        );
        let mut release = KeyEvent::new(KeyCode::Char('q'), KeyModifiers::NONE);
        release.kind = KeyEventKind::Release;
        assert_eq!(key(release), None);
    }

    #[test]
    fn scroll_stays_inside_the_rows() {
        let mut scroll = Scroll::default();
        scroll.apply(Key::Up, 10, 4);
        assert_eq!(scroll.offset(), 0);
        scroll.apply(Key::PageDown, 10, 4);
        assert_eq!(scroll.offset(), 4);
        scroll.apply(Key::End, 10, 4);
        assert_eq!(scroll.offset(), 6);
        scroll.apply(Key::Down, 10, 4);
        assert_eq!(scroll.offset(), 6);
        scroll.fit(5, 4);
        assert_eq!(scroll.offset(), 1);
        scroll.apply(Key::Home, 5, 4);
        assert_eq!(scroll.offset(), 0);
    }

    #[test]
    fn scroll_stays_at_zero_when_all_rows_fit() {
        let mut scroll = Scroll::default();
        scroll.apply(Key::End, 3, 10);
        assert_eq!(scroll.offset(), 0);
    }
}
