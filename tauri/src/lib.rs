use std::net::{SocketAddr, TcpStream};
use std::process::{Child, Command};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::{Manager, RunEvent};

const BACKEND_PORT: u16 = 7001;
const BACKEND_WAIT: Duration = Duration::from_secs(60);

/// Paketle gelen backend exe'si (externalBin, ana exe'nin yaninda). Gelistirmede backend elle calistirilir.
struct Backend(Mutex<Option<Child>>);

fn spawn_backend() -> std::io::Result<Child> {
  let exe = std::env::current_exe()?;
  let dir = exe.parent().unwrap_or_else(|| std::path::Path::new("."));
  let name = if cfg!(windows) { "repo-runner-backend.exe" } else { "repo-runner-backend" };
  let mut cmd = Command::new(dir.join(name));
  cmd.env("REPO_RUNNER_PORT", BACKEND_PORT.to_string());
  // Zorla kapanmada Exit olayi gelmez: backend bu PID'i izleyip kendini kapatir.
  cmd.env("REPO_RUNNER_PARENT_PID", std::process::id().to_string());
  #[cfg(windows)]
  {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    cmd.creation_flags(CREATE_NO_WINDOW);
  }
  cmd.spawn()
}

fn wait_for_port(port: u16, timeout: Duration) -> bool {
  let addr = SocketAddr::from(([127, 0, 0, 1], port));
  let start = Instant::now();
  while start.elapsed() < timeout {
    if TcpStream::connect_timeout(&addr, Duration::from_millis(300)).is_ok() {
      return true;
    }
    std::thread::sleep(Duration::from_millis(250));
  }
  false
}

/// Backend kullanicinin calistirdigi uygulamalari alt surec olarak acar: agac halinde kapatilir.
fn kill_tree(child: &mut Child) {
  #[cfg(windows)]
  {
    let _ = Command::new("taskkill").args(["/PID", &child.id().to_string(), "/T", "/F"]).output();
  }
  let _ = child.kill();
  let _ = child.wait();
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
  let app = tauri::Builder::default()
    .manage(Backend(Mutex::new(None)))
    .setup(|app| {
      if cfg!(debug_assertions) {
        app.handle().plugin(
          tauri_plugin_log::Builder::default()
            .level(log::LevelFilter::Info)
            .build(),
        )?;
        return Ok(());
      }
      let child = spawn_backend()?;
      *app.state::<Backend>().0.lock().unwrap() = Some(child);
      let handle = app.handle().clone();
      std::thread::spawn(move || {
        if !wait_for_port(BACKEND_PORT, BACKEND_WAIT) {
          log::error!("backend {BACKEND_PORT} portunda acilmadi");
          return;
        }
        if let Some(win) = handle.get_webview_window("main") {
          let url = format!("http://127.0.0.1:{BACKEND_PORT}/").parse().expect("gecerli url");
          let _ = win.navigate(url);
        }
      });
      Ok(())
    })
    .build(tauri::generate_context!())
    .expect("error while building tauri application");

  app.run(|handle, event| {
    if let RunEvent::Exit = event {
      if let Some(mut child) = handle.state::<Backend>().0.lock().unwrap().take() {
        kill_tree(&mut child);
      }
    }
  });
}
