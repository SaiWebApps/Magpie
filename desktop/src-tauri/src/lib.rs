//! Which program runs the server:
//!   1. server-command.json in Magpie's data folder, when present: a JSON
//!      list such as ["…/venv/bin/python", "/Applications/Magpie/magpie_server.py"].
//!      A development Mac uses this to run the server from its checkout.
//!   2. Otherwise the server bundled inside the app (Resources/server).

use std::{
    net::{SocketAddr, TcpStream},
    path::PathBuf,
    process::{Child, Command, Stdio},
    sync::{Arc, Mutex},
    thread,
    time::Duration,
};

use tauri::{
    menu::{Menu, MenuItem, PredefinedMenuItem},
    tray::TrayIconBuilder,
    Emitter, Manager, RunEvent, WindowEvent,
};
#[cfg(target_os = "macos")]
use tauri::ActivationPolicy;
use tauri_plugin_autostart::ManagerExt;

const PORT: u16 = 7865;

/// The login item starts the app with this argument, so it opens without its window.
const HIDDEN_ARG: &str = "--hidden";

/// While the window is open Magpie is a regular app, with a Dock icon, a ⌘Tab
/// entry and its app menu.
fn show_main(app: &tauri::AppHandle) {
    #[cfg(target_os = "macos")]
    {
        let _ = app.set_activation_policy(ActivationPolicy::Regular);
        let _ = app.show();
    }
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

/// Magpie is then only its menu bar icon, with no Dock icon or ⌘Tab entry.
fn hide_main(window: &tauri::Window) {
    let _ = window.hide();
    #[cfg(target_os = "macos")]
    {
        let app = window.app_handle();
        let _ = app.set_activation_policy(ActivationPolicy::Accessory);
        // Hiding the app hands the keyboard back to the app used before it.
        let _ = app.hide();
    }
}

fn server_answers() -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], PORT));
    TcpStream::connect_timeout(&addr, Duration::from_millis(300)).is_ok()
}

fn data_dir() -> Option<PathBuf> {
    std::env::var_os("HOME").map(|home| PathBuf::from(home).join("Library/Application Support/Magpie"))
}

fn server_command(app: &tauri::AppHandle) -> Option<(PathBuf, Vec<String>)> {
    if let Some(file) = data_dir().map(|d| d.join("server-command.json")) {
        if let Ok(text) = std::fs::read_to_string(&file) {
            if let Ok(serde_json::Value::Array(parts)) = serde_json::from_str::<serde_json::Value>(&text) {
                let parts: Vec<String> = parts.iter().filter_map(|p| p.as_str().map(String::from)).collect();
                if let Some((program, args)) = parts.split_first() {
                    return Some((PathBuf::from(program), args.to_vec()));
                }
            }
        }
    }
    let bundled = app.path().resource_dir().ok()?.join("server/magpie-server/magpie-server");
    bundled.exists().then(|| (bundled, Vec::new()))
}

fn supervise(app: tauri::AppHandle, child: Arc<Mutex<Option<Child>>>) {
    thread::spawn(move || loop {
        let exited = {
            let mut slot = child.lock().unwrap();
            match slot.as_mut() {
                Some(running) => matches!(running.try_wait(), Ok(Some(_))),
                None => true,
            }
        };
        if exited && !server_answers() {
            if let Some((program, args)) = server_command(&app) {
                let log = data_dir()
                    .map(|d| d.join("../../Logs/Magpie/server-stdout.log"))
                    .and_then(|p| std::fs::OpenOptions::new().create(true).append(true).open(p).ok());
                let mut command = Command::new(&program);
                command.args(&args).stdin(Stdio::null());
                if let Some(file) = log {
                    if let Ok(copy) = file.try_clone() {
                        command.stdout(file).stderr(copy);
                    }
                }
                match command.spawn() {
                    Ok(started) => *child.lock().unwrap() = Some(started),
                    Err(err) => eprintln!("could not start the Magpie server ({}): {err}", program.display()),
                }
            }
        }
        thread::sleep(Duration::from_secs(2));
    });
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let child: Arc<Mutex<Option<Child>>> = Arc::new(Mutex::new(None));
    let for_exit = child.clone();
    let launched_hidden = std::env::args().any(|arg| arg == HIDDEN_ARG);

    #[allow(unused_mut)]
    let mut app = tauri::Builder::default()
        // Must be first: a second launch focuses the running window instead.
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| show_main(app)))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        // Restores size and position only; whether the window shows is decided below.
        .plugin(
            tauri_plugin_window_state::Builder::default()
                .with_state_flags(
                    tauri_plugin_window_state::StateFlags::all()
                        & !tauri_plugin_window_state::StateFlags::VISIBLE,
                )
                .build(),
        )
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            Some(vec![HIDDEN_ARG]),
        ))
        // macOS's standard app menu, except ⌘Q closes the window and Magpie stays
        // in the menu bar. Quitting is in the menu bar icon's menu.
        .menu(|handle| {
            let menu = Menu::default(handle)?;
            if let Some(app_menu) = menu.items()?.first().and_then(|item| item.as_submenu().cloned()) {
                let items = app_menu.items()?;
                // The default app menu ends with the system Quit, which ends the app at once.
                if items.last().is_some_and(|item| item.as_predefined_menuitem().is_some()) {
                    app_menu.remove_at(items.len() - 1)?;
                    app_menu.append(&MenuItem::with_id(handle, "close-window", "Close Window", true, Some("CmdOrCtrl+Q"))?)?;
                }
            }
            Ok(menu)
        })
        .setup(move |app| {
            // Open at login, so the Stash buttons always work: turned on once,
            // the first time Magpie runs. After that it is the person's choice
            // (Settings → Open at login), never forced back on.
            if let Some(marker) = data_dir().map(|d| d.join("app-opened-before")) {
                if !marker.exists() {
                    let _ = app.autolaunch().enable();
                    let _ = std::fs::create_dir_all(marker.parent().unwrap());
                    let _ = std::fs::write(&marker, b"");
                }
            }
            supervise(app.handle().clone(), child.clone());

            if !launched_hidden {
                show_main(app.handle());
            }

            // The menu bar icon opens a menu, as macOS expects.
            let open = MenuItem::with_id(app, "open", "Open Magpie", true, Some("CmdOrCtrl+O"))?;
            let buttons = MenuItem::with_id(app, "youtube", "Stash Buttons on YouTube…", true, None::<&str>)?;
            let settings = MenuItem::with_id(app, "settings", "Settings…", true, Some("CmdOrCtrl+,"))?;
            let quit = MenuItem::with_id(app, "quit", "Quit Magpie (the Stash buttons stop working)", true, Some("CmdOrCtrl+Q"))?;
            let menu = Menu::with_items(app, &[
                &open, &buttons, &settings, &PredefinedMenuItem::separator(app)?, &quit,
            ])?;
            TrayIconBuilder::with_id("magpie")
                .icon(app.default_window_icon().cloned().expect("app icon"))
                .tooltip("Magpie")
                .menu(&menu)
                .show_menu_on_left_click(true)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "open" => show_main(app),
                    "youtube" | "settings" => {
                        show_main(app);
                        let _ = app.emit("show", event.id.as_ref());
                    }
                    "quit" => app.exit(0),
                    "close-window" => {
                        if let Some(window) = app.get_webview_window("main") {
                            let _ = window.close();
                        }
                    }
                    _ => {}
                })
                .build(app)?;
            Ok(())
        })
        // Closing the window hides it; the app keeps serving the Stash buttons.
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                hide_main(window);
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building Magpie");

    // Set before launch finishes, so a login launch never shows a Dock icon.
    #[cfg(target_os = "macos")]
    app.set_activation_policy(if launched_hidden {
        ActivationPolicy::Accessory
    } else {
        ActivationPolicy::Regular
    });

    app.run(move |app, event| match event {
        RunEvent::Reopen { .. } => show_main(app),
        RunEvent::Exit => {
            if let Some(mut running) = for_exit.lock().unwrap().take() {
                let _ = running.kill();
            }
        }
        _ => {}
    });
}
