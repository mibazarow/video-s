#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::path::{Path, PathBuf};
use std::process::{Child, Command};
use std::sync::Mutex;

use tauri::Manager;

struct ServerChild(Mutex<Option<Child>>);

impl Drop for ServerChild {
    fn drop(&mut self) {
        if let Ok(mut guard) = self.0.lock() {
            if let Some(mut child) = guard.take() {
                let _ = child.kill();
            }
        }
    }
}

fn repo_root() -> PathBuf {
    if let Ok(home) = std::env::var("VIDEO_S_HOME") {
        let path = PathBuf::from(home);
        if path.file_name().map(|n| n == "src-tauri").unwrap_or(false) {
            return path.parent().unwrap_or(&path).to_path_buf();
        }
        return path;
    }
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    manifest.parent().unwrap_or(&manifest).to_path_buf()
}

fn start_server(root: &Path) -> Option<Child> {
    let python = std::env::var("VIDEO_S_PYTHON")
        .unwrap_or_else(|_| "/opt/homebrew/bin/python3.14".to_string());
    Command::new(python)
        .args(["-m", "video_s.server"])
        .current_dir(root)
        .spawn()
        .ok()
}

#[tauri::command]
fn open_out() -> String {
    let out = std::env::var("VIDEO_S_OUT")
        .unwrap_or_else(|_| "/Users/mb/Movies/MONTAZ/OUT".to_string());
    let _ = Command::new("open").arg(&out).spawn();
    out
}

fn main() {
    let root = repo_root();
    let child = start_server(&root);
    let app = tauri::Builder::default()
        .manage(ServerChild(Mutex::new(child)))
        .invoke_handler(tauri::generate_handler![open_out])
        .build(tauri::generate_context!())
        .expect("error while building VIDEO-S");
    app.run(|app_handle, event| {
        if let tauri::RunEvent::Exit = event {
            if let Some(state) = app_handle.try_state::<ServerChild>() {
                if let Ok(mut guard) = state.0.lock() {
                    if let Some(mut child) = guard.take() {
                        let _ = child.kill();
                    }
                }
            }
        }
    });
}
