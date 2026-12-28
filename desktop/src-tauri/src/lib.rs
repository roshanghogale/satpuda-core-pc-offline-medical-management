//! Satpuda desktop shell — starts the local Python data engine with the window
//! (127.0.0.1 only). Same offline model as the classic EXE; no cloud server.

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::{AppHandle, Manager, RunEvent, State, WindowEvent};
use tauri_plugin_log::{RotationStrategy, Target, TargetKind, TimezoneStrategy};

const API_HOST: &str = "127.0.0.1";
const API_PORT: u16 = 8765;
/// Must match core.desktop_api.API_REVISION (settings + inventory/history pages).
const REQUIRED_API_REVISION: u32 = 55;

/// The engine dies with this window, however the window goes (4 Dec 2026, a shop:
/// "the engine still stays open until the restart"). The X button already stops it
/// below; this covers the rest -- the app crashing, WebView2 failing, Task Manager
/// ending app.exe -- where no exit code runs. The engine is put in a Windows job
/// that closes, and kills it, when this process ends. Processes the ENGINE starts
/// (the installer from the Update button, the voice service) break away silently,
/// so an update can still replace the app after it closes.
#[cfg(windows)]
mod engine_job {
    use std::ffi::c_void;
    use std::os::windows::io::AsRawHandle;
    use std::process::Child;
    use std::sync::OnceLock;

    #[repr(C)]
    #[derive(Default)]
    struct BasicLimits {
        per_process_user_time: i64,
        per_job_user_time: i64,
        limit_flags: u32,
        minimum_working_set: usize,
        maximum_working_set: usize,
        active_process_limit: u32,
        affinity: usize,
        priority_class: u32,
        scheduling_class: u32,
    }

    #[repr(C)]
    #[derive(Default)]
    struct ExtendedLimits {
        basic: BasicLimits,
        io: [u64; 6],
        process_memory_limit: usize,
        job_memory_limit: usize,
        peak_process_memory: usize,
        peak_job_memory: usize,
    }

    const JOB_OBJECT_EXTENDED_LIMIT_INFORMATION: i32 = 9;
    const JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK: u32 = 0x1000;
    const JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: u32 = 0x2000;

    #[link(name = "kernel32")]
    extern "system" {
        fn CreateJobObjectW(attributes: *mut c_void, name: *const u16) -> *mut c_void;
        fn SetInformationJobObject(job: *mut c_void, class: i32, info: *const c_void, len: u32) -> i32;
        fn AssignProcessToJobObject(job: *mut c_void, process: *mut c_void) -> i32;
    }

    /// The job handle, kept open for the life of the app (never closed by hand:
    /// Windows closes it when the process ends, and that is the kill).
    static JOB: OnceLock<usize> = OnceLock::new();

    fn job() -> Option<*mut c_void> {
        let h = *JOB.get_or_init(|| unsafe {
            let h = CreateJobObjectW(std::ptr::null_mut(), std::ptr::null());
            if h.is_null() {
                return 0;
            }
            let mut info = ExtendedLimits::default();
            info.basic.limit_flags =
                JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK;
            let ok = SetInformationJobObject(
                h,
                JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                &info as *const ExtendedLimits as *const c_void,
                std::mem::size_of::<ExtendedLimits>() as u32,
            );
            if ok == 0 {
                return 0;
            }
            h as usize
        });
        if h == 0 { None } else { Some(h as *mut c_void) }
    }

    pub fn tie_to_app(child: &Child) {
        let Some(job) = job() else {
            log::warn!("engine job: not available; the engine stops only on a normal close");
            return;
        };
        let ok = unsafe { AssignProcessToJobObject(job, child.as_raw_handle() as *mut c_void) };
        if ok == 0 {
            log::warn!("engine job: could not add the engine ({})", std::io::Error::last_os_error());
        }
    }
}

#[cfg(not(windows))]
mod engine_job {
    pub fn tie_to_app(_child: &std::process::Child) {}
}

struct ApiState {
    /// Child we spawned (kill on exit). None if engine was already running.
    child: Mutex<Option<Child>>,
    /// Serialize spawn+wait so setup() and JS invoke cannot kill each other.
    boot: Mutex<()>,
}

fn repo_root() -> PathBuf {
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let root = manifest.join("../..");
    root.canonicalize().unwrap_or(root)
}

/// Folder containing SatpudaCore_Desktop.exe (release) or target/debug (dev).
fn app_root() -> PathBuf {
    std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.to_path_buf()))
        .unwrap_or_else(repo_root)
}

/// %LOCALAPPDATA%\VeterinaryApp — the app's own data folder, and the same one
/// core/frozen_appdata_setup.py:_appdata_dir() resolves, fallback included.
fn app_data_dir() -> PathBuf {
    let base = std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("HOME").map(PathBuf::from))
        .or_else(|| std::env::var_os("USERPROFILE").map(PathBuf::from))
        .unwrap_or_else(|| PathBuf::from("."));
    base.join("VeterinaryApp")
}

/// Where the engine's stdout/stderr go.
///
/// NOT inside the installed folder, and that is the whole point. This used to
/// be `<engine dir>\config\desktop_api.log`, i.e. inside `app\`, and it cost
/// twice:
///
///   * the shell holds the file open for the engine's entire run, and the
///     updater upgrades by RENAMING `app\` — Windows allows that over a
///     running .exe but not over a file held with no sharing, so an in-place
///     update failed with Access Denied on this one file;
///   * launching the app once on the build machine before zipping put that
///     machine's log inside the folder shipped to every shop.
///
/// %LOCALAPPDATA%\VeterinaryApp is where the store databases already live, it
/// is per-user writable, and the updater never touches it. `root` is still
/// taken so a dev checkout that cannot reach AppData falls back to beside the
/// engine rather than failing to start.
fn engine_log_path(root: &Path) -> PathBuf {
    let dir = app_data_dir().join("logs");
    if std::fs::create_dir_all(&dir).is_ok() {
        return dir.join("desktop_api.log");
    }
    root.join("config").join("desktop_api.log")
}

fn http_get_local(path: &str) -> Option<String> {
    http_get_local_timeout(path, Duration::from_secs(2))
}

fn http_get_local_timeout(path: &str, read_timeout: Duration) -> Option<String> {
    let Ok(addr) = format!("{API_HOST}:{API_PORT}").parse::<SocketAddr>() else {
        return None;
    };
    let mut stream =
        TcpStream::connect_timeout(&addr, Duration::from_millis(800)).ok()?;
    let _ = stream.set_read_timeout(Some(read_timeout));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
    let req = format!(
        "GET {path} HTTP/1.1\r\nHost: {API_HOST}:{API_PORT}\r\nConnection: close\r\n\r\n"
    );
    stream.write_all(req.as_bytes()).ok()?;
    let mut buf = String::new();
    stream.read_to_string(&mut buf).ok()?;
    let parts: Vec<&str> = buf.splitn(2, "\r\n\r\n").collect();
    if parts.len() < 2 {
        return None;
    }
    Some(parts[1].to_string())
}

fn api_is_current() -> bool {
    let Some(body) = http_get_local("/api/health") else {
        return false;
    };
    // Require numeric revision only — older engines may advertise settings
    // routes but lack inventory/history page APIs.
    let Ok(v) = serde_json::from_str::<serde_json::Value>(&body) else {
        return false;
    };
    let Some(rev) = v.get("revision").and_then(|x| x.as_u64()) else {
        return false;
    };
    if rev < REQUIRED_API_REVISION as u64 {
        return false;
    }
    // Python 3.8 cannot load PEP 604 annotations (`str | None`).
    if let Some(minor) = v.get("python_minor").and_then(|x| x.as_u64()) {
        if minor < 10 {
            return false;
        }
    }
    engine_is_ours(&v)
}

/// A release app uses only the engine it ships: the same SatpudaEngine.exe, unchanged
/// since that engine started. An engine left running by an earlier install (4 Dec 2026:
/// it stayed open after the app closed, until the PC restarted) passed the revision
/// check, and the new app went on printing with the old engine's code. Now it is
/// stopped and ours is started. Run from source (no engine folder) nothing is compared.
fn engine_is_ours(health: &serde_json::Value) -> bool {
    let Some(dir) = engine_dir(&app_root()) else {
        return true;
    };
    let ours = dir.join(engine_binary_name());
    let theirs = health.get("engine_exe").and_then(|x| x.as_str()).unwrap_or("");
    if theirs.is_empty() {
        log::warn!("engine: the running engine does not say which file it is; replacing it");
        return false;
    }
    let same_file = match (std::fs::canonicalize(&ours), std::fs::canonicalize(theirs)) {
        (Ok(a), Ok(b)) => {
            a.to_string_lossy().to_lowercase() == b.to_string_lossy().to_lowercase()
        }
        _ => false,
    };
    if !same_file {
        log::warn!("engine: the running engine is {theirs}, not ours; replacing it");
        return false;
    }
    let now = std::fs::metadata(&ours)
        .and_then(|m| m.modified())
        .ok()
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|d| d.as_secs());
    let then = health.get("engine_exe_mtime").and_then(|x| x.as_u64());
    if let (Some(now), Some(then)) = (now, then) {
        if now != then {
            log::warn!("engine: SatpudaEngine.exe was replaced since the running engine started; replacing it");
            return false;
        }
    }
    true
}

fn wait_for_current_api(timeout: Duration) -> bool {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if api_is_current() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    api_is_current()
}

fn kill_port_listeners_windows(port: u16) {
    #[cfg(windows)]
    {
        let out = Command::new("netstat")
            .args(["-ano", "-p", "TCP"])
            .output();
        let Ok(out) = out else {
            return;
        };
        let text = String::from_utf8_lossy(&out.stdout);
        let needle = format!("127.0.0.1:{port}");
        let mut pids = std::collections::BTreeSet::new();
        for line in text.lines() {
            if !line.contains(&needle) || !line.contains("LISTENING") {
                continue;
            }
            if let Some(pid) = line.split_whitespace().last() {
                if let Ok(n) = pid.parse::<u32>() {
                    pids.insert(n);
                }
            }
        }
        for pid in pids {
            let mut kill = Command::new("taskkill");
            kill.args(["/PID", &pid.to_string(), "/T", "/F"])
                .stdout(Stdio::null())
                .stderr(Stdio::null());
            apply_no_window(&mut kill);
            let _ = kill.status();
        }
    }
    #[cfg(not(windows))]
    {
        let _ = port;
    }
}

fn apply_no_window(_cmd: &mut Command) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        _cmd.creation_flags(CREATE_NO_WINDOW);
    }
}

fn python_at_least_310(prog: &str, prefix: &[&str]) -> bool {
    let mut cmd = Command::new(prog);
    for a in prefix {
        cmd.arg(a);
    }
    cmd.args([
        "-c",
        "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)",
    ]);
    cmd.stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    apply_no_window(&mut cmd);
    cmd.status().map(|s| s.success()).unwrap_or(false)
}

fn localappdata_pythons() -> Vec<PathBuf> {
    let mut out = Vec::new();
    let Ok(local) = std::env::var("LOCALAPPDATA") else {
        return out;
    };
    for ver in ["Python313", "Python312", "Python311", "Python310"] {
        let p = PathBuf::from(&local)
            .join("Programs")
            .join("Python")
            .join(ver)
            .join("python.exe");
        if p.is_file() {
            out.push(p);
        }
    }
    out
}

fn rotate_engine_logs(log_path: &Path) {
    let stem = log_path
        .file_stem()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| "desktop_api".to_string());
    let dir = match log_path.parent() {
        Some(d) => d,
        None => return,
    };
    let numbered = |n: u32| dir.join(format!("{stem}.{n}.log"));
    let _ = std::fs::remove_file(numbered(3));
    for n in (1..3).rev() {
        let _ = std::fs::rename(numbered(n), numbered(n + 1));
    }
    if log_path.is_file() {
        let _ = std::fs::rename(log_path, numbered(1));
    }
}

fn spawn_engine_with_logs(cmd: &mut Command, log_path: &Path) -> Result<Child, String> {
    let log_dir = log_path
        .parent()
        .ok_or_else(|| "invalid log path".to_string())?;
    std::fs::create_dir_all(log_dir).map_err(|e| format!("Cannot create {}: {e}", log_dir.display()))?;

    // Keep the last runs. File::create wiped the previous run's log the moment
    // the shop reopened the app, so a day that ended with the app closing on
    // its own left nothing to read (28 Dec 2026, one shop). Now
    // desktop_api.log is this run, desktop_api.1.log the one before, up to .3.
    rotate_engine_logs(log_path);
    let log_file = std::fs::File::create(log_path)
        .map_err(|e| format!("Cannot write {}: {e}", log_path.display()))?;
    let err_file = log_file
        .try_clone()
        .map_err(|e| format!("log clone failed: {e}"))?;

    cmd.stdin(Stdio::null())
        .stdout(Stdio::from(log_file))
        .stderr(Stdio::from(err_file));

    apply_no_window(cmd);

    cmd.spawn()
        .map_err(|e| format!("engine spawn failed: {e}"))
}

/// Filename of the bundled, PyInstaller-built engine for this platform.
///
/// Windows produces SatpudaEngine.exe; macOS and Linux produce an extensionless
/// binary. Hard-coding the .exe meant a macOS build could never find its own
/// bundled engine and always fell through to whatever `python3` happened to be
/// on PATH -- fine on a developer machine, impossible to ship.
fn engine_binary_name() -> &'static str {
    if cfg!(windows) {
        "SatpudaEngine.exe"
    } else {
        "SatpudaEngine"
    }
}

fn spawn_sidecar_engine(root: &Path) -> Result<Child, String> {
    spawn_sidecar_engine_at(&root.join("engine"))
}

fn spawn_sidecar_engine_at(engine_dir: &Path) -> Result<Child, String> {
    let exe = engine_dir.join(engine_binary_name());
    if !exe.is_file() {
        return Err(format!(
            "Bundled engine missing:\n{}\nRebuild it with the desktop engine build script for this platform.",
            exe.display()
        ));
    }

    // engine_log_path prefers the app's own AppData folder, which is writable
    // and — unlike anything under the install folder — is never renamed by an
    // update. Its own fallback is beside the engine, which a macOS .app bundle
    // or a signed read-only build may refuse; the OS temp dir is the last
    // resort so a failing engine can still say why.
    let preferred = engine_log_path(engine_dir);
    let log_path = if preferred
        .parent()
        .map(|d| std::fs::create_dir_all(d).is_ok())
        .unwrap_or(false)
    {
        preferred
    } else {
        std::env::temp_dir().join("satpuda_desktop_api.log")
    };
    let mut cmd = Command::new(&exe);
    cmd.current_dir(engine_dir);

    let child = spawn_engine_with_logs(&mut cmd, &log_path)?;
    log::info!(
        "Started bundled data engine (pid {:?}), log {}",
        child.id(),
        log_path.display()
    );
    Ok(child)
}

fn try_spawn_python(
    prog: &str,
    prefix: &[&str],
    script: &Path,
    root: &Path,
    log_path: &Path,
) -> Result<Child, String> {
    if !python_at_least_310(prog, prefix) {
        return Err(format!("{prog} is missing or older than 3.10"));
    }
    let mut cmd = Command::new(prog);
    for a in prefix {
        cmd.arg(a);
    }
    cmd.arg(script).current_dir(root);
    let child = spawn_engine_with_logs(&mut cmd, log_path)?;
    log::info!(
        "Started local data engine via `{prog}` (pid {:?}), log {}",
        child.id(),
        log_path.display()
    );
    Ok(child)
}

fn spawn_python_api(root: &Path) -> Result<Child, String> {
    let script = root.join("run_desktop_api.py");
    if !script.is_file() {
        return Err(format!(
            "Local engine script missing:\n{}\nOpen the project folder that contains run_desktop_api.py.",
            script.display()
        ));
    }

    let log_path = engine_log_path(root);
    let mut last_err = String::from("No Python 3.10+ interpreter found (py/python).");

    for exe in localappdata_pythons() {
        match try_spawn_python(&exe.to_string_lossy(), &[], &script, root, &log_path) {
            Ok(child) => return Ok(child),
            Err(e) => last_err = e,
        }
    }

    // Prefer 3.10+ (PEP 604 `X | Y` types). `py -3` can still launch 3.8.
    let candidates: &[(&str, &[&str])] = &[
        ("py", &["-3.13"]),
        ("py", &["-3.12"]),
        ("py", &["-3.11"]),
        ("py", &["-3.10"]),
        ("python", &[]),
        ("python3", &[]),
        ("py", &["-3"]),
    ];
    for (prog, prefix) in candidates {
        match try_spawn_python(prog, prefix, &script, root, &log_path) {
            Ok(child) => return Ok(child),
            Err(e) => last_err = e,
        }
    }
    Err(last_err)
}

/// Where the bundled engine lives for this platform's app layout.
///
/// Windows keeps resources beside the .exe, so `<root>/engine` is right there.
/// A macOS .app does not: the binary sits in Contents/MacOS while bundled
/// resources go to Contents/Resources. Looking only beside the executable meant
/// the bundled app never found its own engine and silently fell back to a
/// developer python that is not present on a customer's Mac.
fn engine_dir(root: &Path) -> Option<PathBuf> {
    let beside = root.join("engine");
    if beside.join(engine_binary_name()).is_file() {
        return Some(beside);
    }
    if cfg!(target_os = "macos") {
        let resources = root.join("../Resources/engine");
        if resources.join(engine_binary_name()).is_file() {
            return Some(resources);
        }
    }
    None
}

fn spawn_data_engine(root: &Path) -> Result<Child, String> {
    if let Some(dir) = engine_dir(root) {
        return spawn_sidecar_engine_at(&dir);
    }
    let dev_root = repo_root();
    spawn_python_api(&dev_root)
}

fn ensure_engine_running(state: &ApiState) -> Result<&'static str, String> {
    let _boot = state
        .boot
        .lock()
        .map_err(|_| "engine boot lock poisoned".to_string())?;
    if api_is_current() {
        return Ok("ready");
    }
    log::warn!("engine: not answering with the current API; starting it (stale, missing, or died)");

    // Stale or missing engine — free the port and start current code.
    {
        let mut guard = state
            .child
            .lock()
            .map_err(|_| "engine lock poisoned".to_string())?;
        if let Some(mut child) = guard.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
    kill_port_listeners_windows(API_PORT);
    std::thread::sleep(Duration::from_millis(400));

    {
        let mut guard = state
            .child
            .lock()
            .map_err(|_| "engine lock poisoned".to_string())?;
        let root = app_root();
        let child = spawn_data_engine(&root)?;
        engine_job::tie_to_app(&child);
        *guard = Some(child);
    }

    if wait_for_current_api(Duration::from_secs(30)) {
        Ok("started")
    } else {
        let log = engine_log_path(&app_root());
        Err(format!(
            "Local data engine did not start (need settings API revision {REQUIRED_API_REVISION}).\nSee {}",
            log.display()
        ))
    }
}

#[tauri::command]
fn ensure_desktop_api(state: State<'_, ApiState>) -> Result<String, String> {
    ensure_engine_running(&state).map(|s| s.to_string())
}

#[tauri::command]
fn desktop_api_status() -> Result<bool, String> {
    Ok(api_is_current())
}

/// Where the shell and engine logs live (%LOCALAPPDATA%\VeterinaryApp\logs).
fn logs_dir() -> PathBuf {
    app_data_dir().join("logs")
}

/// Settings > Data & System > Data Maintenance > "Open logs folder".
#[tauri::command]
fn open_logs_folder() -> Result<String, String> {
    let dir = logs_dir();
    let _ = std::fs::create_dir_all(&dir);
    #[cfg(windows)]
    {
        let mut cmd = Command::new("explorer");
        cmd.arg(&dir);
        cmd.spawn().map_err(|e| format!("explorer: {e}"))?;
    }
    #[cfg(target_os = "macos")]
    {
        Command::new("open").arg(&dir).spawn().map_err(|e| format!("open: {e}"))?;
    }
    Ok(dir.to_string_lossy().to_string())
}

/// Notices an engine that ended on its own -- a crash, an antivirus kill, an
/// `exit` inside Python -- and writes its exit code to the shell log with the
/// time. Without this the only trace of "the app closed by itself" was a shop
/// phone call (28 Dec 2026). Polls the child every few seconds; cheap.
fn watch_engine(handle: AppHandle) {
    let mut announced_pid: Option<u32> = None;
    loop {
        std::thread::sleep(Duration::from_secs(5));
        let state = match handle.try_state::<ApiState>() {
            Some(s) => s,
            None => continue,
        };
        let mut guard = match state.child.lock() {
            Ok(g) => g,
            Err(_) => continue,
        };
        if let Some(child) = guard.as_mut() {
            let pid = child.id();
            if announced_pid != Some(pid) {
                announced_pid = Some(pid);
                log::info!("engine watchdog: watching pid {pid}");
            }
            match child.try_wait() {
                Ok(Some(status)) => {
                    log::error!(
                        "engine (pid {pid}) ENDED ON ITS OWN: {status}. The window did not ask for it. \
                         See desktop_api.log for its last lines; an antivirus or a crash is the usual cause."
                    );
                    *guard = None;
                }
                Ok(None) => {}
                Err(e) => log::warn!("engine watchdog: try_wait failed: {e}"),
            }
        }
    }
}

/// True while a deliberate restart is in flight, so the exit handler does not
/// mistake it for the shop closing up and take a closing backup. A store switch
/// prompts a restart, and backing up on each one would stall it for no reason.
static RESTARTING: AtomicBool = AtomicBool::new(false);

/// Relaunch the desktop shell (Python engine stops on Exit, then starts again).
#[tauri::command]
fn restart_app(app: AppHandle) {
    log::info!("restart_app asked for by the app (store switch / settings)");
    RESTARTING.store(true, Ordering::SeqCst);
    stop_engine(&app);
    app.restart();
}

fn stop_engine(app: &AppHandle) {
    if let Some(state) = app.try_state::<ApiState>() {
        if let Ok(mut guard) = state.child.lock() {
            if let Some(mut child) = guard.take() {
                // The whole tree, not just the process we started: killing the
                // engine alone left whatever it had started still running, and
                // the app never finished closing.
                #[cfg(windows)]
                {
                    let mut kill = Command::new("taskkill");
                    kill.args(["/PID", &child.id().to_string(), "/T", "/F"])
                        .stdout(Stdio::null())
                        .stderr(Stdio::null());
                    apply_no_window(&mut kill);
                    let _ = kill.status();
                }
                let _ = child.kill();
                let _ = child.wait();
                log::info!("Stopped local data engine");
            }
        }
    }
    // An engine this window did not start (left over from an earlier run that
    // hung) still holds the port. Closing Satpuda must leave nothing behind,
    // or the next start -- and the voice test -- find "the app is running".
    kill_port_listeners_windows(API_PORT);
}

/// The quit work runs once, even though Tauri reports both ExitRequested and Exit.
static QUITTING: AtomicBool = AtomicBool::new(false);

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        // Settings folder boxes open the native folder picker through this.
        .plugin(tauri_plugin_dialog::init())
        .manage(ApiState {
            child: Mutex::new(None),
            boot: Mutex::new(()),
        })
        .invoke_handler(tauri::generate_handler![
            ensure_desktop_api,
            desktop_api_status,
            restart_app,
            open_logs_folder
        ])
        .on_window_event(|window, event| match event {
            WindowEvent::CloseRequested { .. } => {
                log::info!("window '{}': close requested (X button or Alt+F4)", window.label())
            }
            WindowEvent::Destroyed => log::info!("window '{}': destroyed", window.label()),
            _ => {}
        })
        .setup(|app| {
            // Always, not only in debug builds: the shop's own copy of what the
            // window did and when -- engine start/stop, the X button, a crash
            // of the engine, a restart. %LOCALAPPDATA%\VeterinaryApp\logs\
            // app_shell.log, appended across runs, 2 MB then rolled once.
            let mut targets = vec![Target::new(TargetKind::Folder {
                path: logs_dir(),
                file_name: Some("app_shell".into()),
            })];
            if cfg!(debug_assertions) {
                targets.push(Target::new(TargetKind::Stdout));
            }
            app.handle().plugin(
                tauri_plugin_log::Builder::default()
                    .level(log::LevelFilter::Info)
                    .timezone_strategy(TimezoneStrategy::UseLocal)
                    .max_file_size(2_000_000)
                    .rotation_strategy(RotationStrategy::KeepOne)
                    .targets(targets)
                    .build(),
            )?;
            log::info!(
                "==== Satpuda Core shell starting: pid {} exe {} app_root {} ====",
                std::process::id(),
                std::env::current_exe().map(|p| p.display().to_string()).unwrap_or_default(),
                app_root().display()
            );

            let watch_handle = app.handle().clone();
            if let Err(e) = std::thread::Builder::new()
                .name("satpuda-engine-watch".into())
                .spawn(move || watch_engine(watch_handle))
            {
                log::error!("engine watchdog thread: {e}");
            }

            // Never wait for Python on the UI thread — that marks the window
            // "Not Responding" for 10s+ while crates/imports finish.
            let handle = app.handle().clone();
            if let Err(e) = std::thread::Builder::new()
                .name("satpuda-engine-boot".into())
                .spawn(move || {
                    let state = handle.state::<ApiState>();
                    match ensure_engine_running(&state) {
                        Ok(status) => log::info!("Local data engine: {status}"),
                        Err(e) => log::error!("{e}"),
                    }
                })
            {
                log::error!("engine boot thread: {e}");
            }

            // Match classic Python main window: open maximized (zoomed).
            if let Some(win) = app.get_webview_window("main") {
                let _ = win.maximize();
                let _ = win.set_focus();
            }

            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|app_handle, event| {
            if matches!(event, RunEvent::Exit | RunEvent::ExitRequested { .. }) {
                if QUITTING.swap(true, Ordering::SeqCst) {
                    return;
                }
                let how = match &event {
                    RunEvent::ExitRequested { code, .. } => format!("exit requested, code {code:?}"),
                    _ => "exit".to_string(),
                };
                log::info!(
                    "shell quitting: {how}; restarting={}",
                    RESTARTING.load(Ordering::SeqCst)
                );
                // Gone from the screen the moment the shop presses X; the
                // backup and the engine shutdown below happen behind it.
                // Before, the window sat there frozen for up to two minutes
                // (60 s per exit event, and there are two) and looked as if it
                // would not close at all.
                for (_, win) in app_handle.webview_windows() {
                    let _ = win.hide();
                }
                // Ask the engine for the closing backup of the day BEFORE
                // killing it. It cannot do this on its own: the kill below is a
                // SIGKILL/TerminateProcess, so no Python shutdown code runs on a
                // real quit and the close slot was never filled. The engine
                // makes the call idempotent, so both exit events are safe.
                //
                // Bounded on purpose. Offline this gzips one local file and is
                // quick; online it materialises the whole store from the server
                // first, so the budget has to be generous -- but it must stay a
                // budget. A shop shutting down at night must never be left with
                // a window that will not close, and a skipped backup is no
                // worse than today, where it never ran at all.
                //
                // NOT YET PROVEN ON A REAL QUIT: this is the one change here
                // that a dev terminal cannot exercise, because Ctrl-C takes a
                // different path entirely.
                if !RESTARTING.load(Ordering::SeqCst) {
                    let _ = http_get_local_timeout(
                        "/api/backup/close",
                        Duration::from_secs(25),
                    );
                }
                stop_engine(&app_handle);
            }
        });
}
