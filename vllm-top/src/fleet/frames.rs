use super::*;
use std::{
    io::{BufReader, Write},
    os::unix::fs::OpenOptionsExt,
    path::Path,
};

fn create(path: &Path) -> Result<fs::File> {
    Ok(fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)?)
}

fn write(file: &mut fs::File, report: &Report) -> Result<()> {
    serde_json::to_writer(&mut *file, report)?;
    file.write_all(b"\n")?;
    Ok(())
}

pub(super) fn export(report: &Report) -> Result<String> {
    let ts = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)?
        .as_nanos();
    let path = format!("/tmp/vllm-top-snapshot-{ts}.json");
    write(&mut create(Path::new(&path))?, report)?;
    Ok(path)
}

type Playback = Box<dyn Iterator<Item = serde_json::Result<Report>>>;
pub(super) struct Frames {
    windows: Vec<Window>,
    modified: Option<std::time::SystemTime>,
    input: Option<Playback>,
    output: Option<fs::File>,
    gpu_cache: GpuCache,
    pub(crate) config: FleetConfig,
}

impl Frames {
    pub(super) fn new(cli: &Cli, config: FleetConfig) -> Result<Self> {
        let input = if let Some(path) = &cli.replay {
            let reader = BufReader::new(fs::File::open(path)?);
            Some(
                Box::new(serde_json::Deserializer::from_reader(reader).into_iter::<Report>())
                    as Playback,
            )
        } else {
            None
        };
        Ok(Self {
            windows: vec![Window::default(); config.hosts.len()],
            modified: None,
            input,
            output: cli.record.as_deref().map(create).transpose()?,
            gpu_cache: GpuCache::default(),
            config,
        })
    }
    pub(super) fn next(&mut self, cli: &Arc<Cli>, history: &mut History) -> Result<Option<Report>> {
        if let Some(input) = &mut self.input {
            let Some(report) = input.next().transpose()? else {
                return Ok(None);
            };
            ensure!(
                report.workers.iter().all(|w| w["id"].is_string()),
                "invalid replay worker"
            );
            replay_history(&report, history);
            return Ok(Some(report));
        }
        let report = if let Some(path) = &cli.fleet_file {
            match live_frame(path) {
                Ok((modified, report)) => {
                    if self.modified != Some(modified) {
                        replay_history(&report, history);
                        self.modified = Some(modified);
                    }
                    report
                }
                Err(_) => {
                    history.clear();
                    self.modified = None;
                    Report {
                        errors: vec!["STALE or unavailable controller feed".into()],
                        ..Report::default()
                    }
                }
            }
        } else {
            let mut report = poll(&self.config, cli.clone(), &mut self.windows, &mut self.gpu_cache);
            update(&mut report, history);
            report
        };
        if let Some(file) = &mut self.output {
            write(file, &report)?;
        }
        Ok(Some(report))
    }
}

fn live_frame(path: &Path) -> Result<(std::time::SystemTime, Report)> {
    let file = fs::File::open(path)?;
    let modified = file.metadata()?.modified()?;
    ensure!(modified.elapsed()? <= Duration::from_secs(15), "expired");
    let report: Report = serde_json::from_reader(BufReader::new(file))?;
    ensure!(
        report.workers.iter().all(|w| w["id"].is_string()),
        "invalid worker"
    );
    Ok((modified, report))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn private_snapshot_cannot_overwrite_existing_file() {
        use std::os::unix::fs::PermissionsExt;
        let path = export(&Report::default()).unwrap();
        assert!(create(Path::new(&path)).is_err());
        assert_eq!(
            fs::metadata(&path).unwrap().permissions().mode() & 0o777,
            0o600
        );
        let _: Report = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
        fs::remove_file(path).unwrap();
    }
}
