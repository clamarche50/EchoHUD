use std::{
    fs,
    io::{BufRead, BufReader},
    net::{SocketAddr, TcpStream},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::Mutex,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use tauri::{AppHandle, Manager};

#[derive(Default)]
pub struct Startup(pub Mutex<String>);

fn status(app: &AppHandle, message: impl Into<String>) {
    if let Ok(mut current) = app.state::<Startup>().0.lock() {
        *current = message.into();
    }
}

#[tauri::command]
pub fn startup_status(state: tauri::State<'_, Startup>) -> String {
    state.0.lock().map(|s| s.clone()).unwrap_or_default()
}

fn command(program: &Path) -> Command {
    let mut cmd = Command::new(program);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    cmd
}

fn install(resources: &Path, cache: &Path) -> Result<PathBuf, String> {
    let version = fs::read_to_string(resources.join("runtime-id")).map_err(|e| e.to_string())?;
    if version.len() != 64 || !version.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err("Invalid runtime identifier".into());
    }
    let target = cache.join(version);
    let executable = if cfg!(windows) {
        "python.exe"
    } else {
        "bin/python3.12"
    };
    if !target.join(executable).is_file() {
        fs::create_dir_all(cache).map_err(|e| e.to_string())?;
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        let temp = cache.join(format!("install-{}-{nonce}", std::process::id()));
        fs::create_dir(&temp).map_err(|e| e.to_string())?;
        #[cfg(windows)]
        let tar = PathBuf::from(std::env::var_os("SystemRoot").ok_or("Missing SystemRoot")?)
            .join("System32/tar.exe");
        #[cfg(not(windows))]
        let tar = PathBuf::from("/usr/bin/tar");
        let result = command(&tar)
            .arg("-xf")
            .arg(resources.join("backend.tar.gz"))
            .arg("-C")
            .arg(&temp)
            .status();
        let ready = matches!(result, Ok(exit) if exit.success()) && temp.join(executable).is_file();
        if ready && fs::rename(&temp, &target).is_ok() {
            return Ok(target.join(executable));
        }
        let _ = fs::remove_dir_all(&temp);
        if !ready || !target.join(executable).is_file() {
            return Err("Could not unpack the desktop runtime. Check available disk space.".into());
        }
    }
    Ok(target.join(executable))
}

fn run(app: &AppHandle, resources: PathBuf) -> Result<(), String> {
    let address = SocketAddr::from(([127, 0, 0, 1], 8765));
    if TcpStream::connect_timeout(&address, Duration::from_millis(300)).is_ok() {
        status(app, "Connecting to the existing local backend");
        return Ok(());
    }
    status(app, "Preparing the local voice runtime");
    let cache = app
        .path()
        .app_local_data_dir()
        .map_err(|e| e.to_string())?
        .join("runtimes");
    let python = install(&resources, &cache)?;
    let mut child = command(&python)
        .args(["-I", "-u", "-m", "echo_backend.desktop_runtime"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .map_err(|e| e.to_string())?;
    // Keep stdin open while the HUD owns this backend. OS closes the pipe even on a HUD crash.
    let _lifetime = child.stdin.take();
    let output = child.stdout.take().ok_or("Missing runtime output")?;
    let mut failed = false;
    for line in BufReader::new(output).lines().map_while(Result::ok) {
        if let Some(message) = line.strip_prefix("ECHOHUD: ") {
            failed = message.starts_with("Startup failed");
            status(app, message);
        }
    }
    let exit = child.wait().map_err(|e| e.to_string())?;
    if !exit.success() && !failed {
        return Err("The voice backend exited. Reopen EchoHUD to retry.".into());
    }
    Ok(())
}

pub fn start(app: AppHandle) -> tauri::Result<()> {
    let resources = app.path().resource_dir()?.join("managed");
    if resources.join("runtime-id").is_file() {
        std::thread::spawn(move || {
            if let Err(error) = run(&app, resources) {
                status(&app, error);
            }
        });
    }
    Ok(())
}
