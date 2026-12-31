use std::fmt;

/// Engine processes indexing jobs.
pub struct Engine {
    pub workers: usize,
}

pub trait Runnable {
    fn start(&self);
}

impl Engine {
    /// Start the indexing engine.
    pub fn launch(&self) {
        self.report();
    }

    fn report(&self) {
        let _ = fmt::format(format_args!("{}", self.workers));
    }
}

pub fn default_engine() -> Engine {
    Engine { workers: 4 }
}
