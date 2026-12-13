use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use tauri::{AppHandle, Emitter, Manager, State};

#[derive(Default, Clone)]
struct Runtime(Arc<Mutex<Option<Child>>>);

fn select_v2(action: &str, request: &Value) -> bool {
    match std::env::var("LOOP_BACKEND").unwrap_or_default().as_str() {
        "legacy" => false,
        "v2" | "code_agent_v2" => true,
        _ => {
            if action == "run" {
                request
                    .get("config")
                    .and_then(|config| config.get("agent_backend"))
                    .and_then(Value::as_str)
                    .map(|value| value != "legacy")
                    .unwrap_or(true)
            } else {
                true
            }
        }
    }
}

fn command(app: &AppHandle, action: &str, v2: bool) -> Result<Command, String> {
    let (source_rel, packaged_rel) = if v2 {
        ("../backend_v2/bridge.py", "backend_v2/bridge.py")
    } else {
        ("../backend/main.py", "backend/main.py")
    };
    let source = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join(source_rel);
    let packaged = app.path().resource_dir().map_err(|e| e.to_string())?.join(packaged_rel);
    let backend = if packaged.exists() { packaged } else if source.exists() { source } else { return Err("Python backend was not found in the package or source workspace".into()); };
    let data = app.path().app_data_dir().map_err(|e| e.to_string())?;
    std::fs::create_dir_all(&data).map_err(|e| e.to_string())?;
    let local_python = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../.venv/bin/python");
    let python = std::env::var("LOOP_PYTHON").unwrap_or_else(|_| {
        if local_python.exists() { local_python.to_string_lossy().into_owned() }
        else { "python3".into() }
    });
    let mut cmd = Command::new(python);
    cmd.arg("-u").arg(backend).arg(action).arg("--data").arg(data)
        .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
    Ok(cmd)
}

#[tauri::command]
async fn backend_request(app: AppHandle, action: String, request: Value) -> Result<Value, String> {
    if !["dashboard", "read", "export", "export_gds", "export_artifact", "capabilities"].contains(&action.as_str()) { return Err("Unsupported action".into()); }
    tauri::async_runtime::spawn_blocking(move || {
        let v2 = select_v2(&action, &request);
        let mut child = command(&app, &action, v2)?.spawn().map_err(|e| format!("Cannot start Python: {e}"))?;
        if let Some(mut stdin) = child.stdin.take() {
            writeln!(stdin, "{}", request).map_err(|e| e.to_string())?;
        }
        let output = child.wait_with_output().map_err(|e| e.to_string())?;
        let value: Value = serde_json::from_slice(&output.stdout).map_err(|_| "Backend returned an invalid response".to_string())?;
        if let Some(error) = value.get("error") { return Err(error.as_str().unwrap_or("Backend error").to_string()); }
        Ok(value)
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
fn start_run(app: AppHandle, runtime: State<Runtime>, request: Value) -> Result<(), String> {
    let mut lock = runtime.0.lock().map_err(|e| e.to_string())?;
    if lock.is_some() { return Err("A loop is already running".into()); }
    let v2 = select_v2("run", &request);
    let mut child = command(&app, "run", v2)?.spawn().map_err(|e| format!("Cannot start Python: {e}"))?;
    writeln!(child.stdin.as_mut().ok_or("Missing backend input")?, "{}", request).map_err(|e| e.to_string())?;
    let stdout = child.stdout.take().ok_or("Missing backend output")?;
    *lock = Some(child);
    let state = runtime.0.clone();
    std::thread::spawn(move || {
        let mut terminal = false;
        for line in BufReader::new(stdout).lines() {
            match line {
                Ok(line) => if let Ok(event) = serde_json::from_str::<Value>(&line) {
                    if event.get("stage").and_then(Value::as_str) == Some("answer") { terminal = true; }
                    let _ = app.emit("loop:event", event);
                },
                Err(_) => break,
            }
        }
        if let Ok(mut lock) = state.lock() {
            if let Some(mut child) = lock.take() { let _ = child.wait(); }
        }
        let _ = app.emit("loop:exit", json!({"terminal":terminal}));
    });
    Ok(())
}

#[tauri::command]
fn cancel_run(runtime: State<Runtime>) -> Result<(), String> {
    let mut lock = runtime.0.lock().map_err(|e| e.to_string())?;
    if let Some(child) = lock.as_mut() {
        writeln!(child.stdin.as_mut().ok_or("Missing backend input")?, "cancel").map_err(|e| e.to_string())?;
    }
    Ok(())
}

pub fn run() {
    tauri::Builder::default().manage(Runtime::default())
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![backend_request, start_run, cancel_run])
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                let state = window.state::<Runtime>();
                if let Ok(mut lock) = state.0.lock() {
                    if let Some(child) = lock.as_mut() {
                        // Keep the window alive until cooperative shutdown saves evidence.
                        api.prevent_close();
                        if let Some(stdin) = child.stdin.as_mut() { let _ = writeln!(stdin, "cancel"); }
                        let _ = window.emit("loop:closing", "Stopping the active loop. Close again after it stops.");
                    }
                };
            }
        })
        .run(tauri::generate_context!()).expect("Unable to start Loop Studio");
}
