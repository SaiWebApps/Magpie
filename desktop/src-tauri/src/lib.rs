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

use serde_json::Value;
use tauri::{
    menu::{Menu, MenuItem, PredefinedMenuItem},
    tray::TrayIconBuilder,
    AppHandle, Emitter, Manager, RunEvent, WebviewUrl, WebviewWindowBuilder, WindowEvent, Wry,
};
#[cfg(target_os = "macos")]
use tauri::ActivationPolicy;
use tauri_plugin_autostart::ManagerExt;
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};

const PORT: u16 = 7865;
const SETTINGS: &str = "settings";
const YOUTUBE: &str = "youtube";
const TRAY: &str = "magpie";

const STASH_FORM_JS: &str = include_str!("../../../stash_form.js");
const USERSCRIPT_JS: &str = include_str!("../../../magpie.user.js");

/// The login item starts the app with this argument, so it opens without its window.
const HIDDEN_ARG: &str = "--hidden";

/// While a window is open Magpie is a regular app, with a Dock icon, a ⌘Tab
/// entry and its app menu.
fn regular(app: &AppHandle) {
    #[cfg(target_os = "macos")]
    {
        let _ = app.set_activation_policy(ActivationPolicy::Regular);
        let _ = app.show();
    }
}

fn show_main(app: &AppHandle) {
    regular(app);
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

/// With no window open Magpie is only its menu bar icon, with no Dock icon or
/// ⌘Tab entry. closing is the window going away now, which may still be listed.
fn to_menu_bar(app: &AppHandle, closing: &str) {
    let open = app.webview_windows().into_iter()
        .any(|(label, w)| label != closing && w.is_visible().unwrap_or(false));
    if open {
        return;
    }
    #[cfg(target_os = "macos")]
    {
        let _ = app.set_activation_policy(ActivationPolicy::Accessory);
        // Hiding the app hands the keyboard back to the app used before it.
        let _ = app.hide();
    }
}

/// Settings is a window of its own. It shows itself once it has drawn, so it
/// never opens blank; the fallback covers a page that fails to.
fn show_settings(app: &AppHandle, tab: Option<&str>) {
    regular(app);
    if let Some(window) = app.get_webview_window(SETTINGS) {
        if let Some(tab) = tab {
            let _ = app.emit_to(SETTINGS, "settings-tab", tab);
        }
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
        return;
    }
    let tab = serde_json::to_string(tab.unwrap_or("general")).unwrap_or_else(|_| "\"general\"".into());
    let built = WebviewWindowBuilder::new(app, SETTINGS, WebviewUrl::App("index.html".into()))
        .title("General")
        .inner_size(600.0, 300.0)
        .min_inner_size(480.0, 240.0)
        .resizable(true)
        .maximizable(false)
        .minimizable(false)
        .center()
        .visible(false)
        .initialization_script(format!("window.__MAGPIE_SETTINGS_TAB__ = {tab};"))
        .build();
    match built {
        Ok(window) => {
            thread::spawn(move || {
                thread::sleep(Duration::from_millis(1500));
                if !window.is_visible().unwrap_or(true) {
                    let _ = window.show();
                    let _ = window.set_focus();
                }
            });
        }
        Err(err) => eprintln!("could not open Settings: {err}"),
    }
}

#[tauri::command]
async fn open_settings(app: AppHandle, tab: Option<String>) {
    show_settings(&app, tab.as_deref());
}

/// Built-in YouTube browser window with Magpie's Stash buttons pre-injected.
/// Lets anyone stash directly from YouTube without installing a browser extension.
fn youtube_init_script() -> String {
    let shim = r#"(function () {
  if (!/(^|\.)youtube\.com$/i.test(location.hostname)) return;
  if (window.__MAGPIE_EMBEDDED_YT__) return;
  window.__MAGPIE_EMBEDDED_YT__ = true;
  window.GM_xmlhttpRequest = function (details) {
    const controller = new AbortController();
    const opts = {
      method: details.method || "GET",
      headers: details.headers || {},
      signal: controller.signal,
    };
    if (details.data !== undefined && details.data !== null) {
      opts.body = details.data;
    }
    fetch(details.url, opts).then(async (resp) => {
      if (details.onreadystatechange && resp.body && resp.body.getReader) {
        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let text = "";
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          text += decoder.decode(value, { stream: true });
          details.onreadystatechange({
            readyState: 3,
            status: resp.status,
            statusText: resp.statusText,
            responseText: text,
          });
        }
        text += decoder.decode();
        details.onreadystatechange({
          readyState: 4,
          status: resp.status,
          statusText: resp.statusText,
          responseText: text,
        });
        if (details.onload) {
          details.onload({ status: resp.status, statusText: resp.statusText, responseText: text });
        }
      } else {
        const text = await resp.text();
        if (details.onreadystatechange) {
          details.onreadystatechange({ readyState: 4, status: resp.status, statusText: resp.statusText, responseText: text });
        }
        if (details.onload) {
          details.onload({ status: resp.status, statusText: resp.statusText, responseText: text });
        }
      }
    }).catch((err) => {
      if (details.onerror) details.onerror(err);
    });
    return { abort: () => controller.abort() };
  };
  function boot() {
"#;
    let footer = r#"
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    boot();
  }
})();"#;
    format!("{shim}\n{STASH_FORM_JS}\n{USERSCRIPT_JS}\n{footer}")
}

fn show_youtube(app: &AppHandle) {
    regular(app);
    if let Some(window) = app.get_webview_window(YOUTUBE) {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
        return;
    }
    let url = match "https://www.youtube.com/".parse() {
        Ok(u) => WebviewUrl::External(u),
        Err(_) => return,
    };
    let built = WebviewWindowBuilder::new(app, YOUTUBE, url)
        .title("YouTube — Magpie")
        .inner_size(1200.0, 820.0)
        .min_inner_size(800.0, 560.0)
        .resizable(true)
        .center()
        .initialization_script(youtube_init_script())
        .build();
    if let Err(err) = built {
        eprintln!("could not open YouTube window: {err}");
    }
}

#[tauri::command]
async fn open_youtube(app: AppHandle) {
    show_youtube(&app);
}

#[tauri::command]
async fn open_safari_extensions() {
    #[cfg(target_os = "macos")]
    {
        let _ = Command::new("open").args(["-a", "Safari"]).status();
        let _ = Command::new("osascript")
            .args([
                "-e",
                r#"tell application "Safari" to activate"#,
                "-e",
                r#"tell application "System Events" to keystroke "," using command down"#,
            ])
            .status();
    }
}

fn server_answers() -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], PORT));
    TcpStream::connect_timeout(&addr, Duration::from_millis(300)).is_ok()
}

fn data_dir() -> Option<PathBuf> {
    std::env::var_os("HOME").map(|home| PathBuf::from(home).join("Library/Application Support/Magpie"))
}

fn server_command(app: &AppHandle) -> Option<(PathBuf, Vec<String>)> {
    if let Some(file) = data_dir().map(|d| d.join("server-command.json")) {
        if let Ok(text) = std::fs::read_to_string(&file) {
            if let Ok(Value::Array(parts)) = serde_json::from_str::<Value>(&text) {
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

fn supervise(app: AppHandle, child: Arc<Mutex<Option<Child>>>) {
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

// ---- the downloads, as the menu bar shows them ----

#[derive(Clone, Default, PartialEq)]
struct Downloads {
    /// The download running now: its name, and how far it is (a percent, or
    /// "3 of 12" for a playlist).
    running: Option<(String, String)>,
    waiting: usize,
    failed: usize,
}

impl Downloads {
    fn unfinished(&self) -> usize {
        usize::from(self.running.is_some()) + self.waiting
    }
}

fn plural(n: usize, one: &str, many: &str) -> String {
    format!("{n} {}", if n == 1 { one } else { many })
}

/// None when the server isn't answering, so the menu keeps what it last said.
fn read_downloads(agent: &ureq::Agent, token: &mut Option<String>) -> Option<Downloads> {
    let base = format!("http://127.0.0.1:{PORT}");
    if token.is_none() {
        let answer: Value = agent.get(&format!("{base}/token")).call().ok()?.into_json().ok()?;
        *token = answer.get("token").and_then(Value::as_str).map(String::from);
    }
    let bearer = format!("Bearer {}", token.as_deref()?);
    let answer: Value = match agent.get(&format!("{base}/jobs/recent")).set("Authorization", &bearer).call() {
        Ok(response) => response.into_json().ok()?,
        Err(ureq::Error::Status(401, _)) => {
            // A restarted server has a new token.
            *token = None;
            return None;
        }
        Err(_) => return None,
    };
    let mut downloads = Downloads::default();
    for job in answer.get("jobs").and_then(Value::as_array)? {
        match job.get("state").and_then(Value::as_str) {
            Some("running") if downloads.running.is_none() => {
                let name = job.get("name").and_then(Value::as_str).unwrap_or("").trim().to_string();
                let message = job.get("message");
                let number = |key: &str| message.and_then(|m| m.get(key)).and_then(Value::as_f64);
                let progress = match (number("current"), number("total"), number("percent")) {
                    (Some(current), Some(total), _) if total > 1.0 => format!("{current:.0} of {total:.0}"),
                    (_, _, Some(percent)) => format!("{:.0}%", percent.clamp(0.0, 100.0)),
                    _ => String::new(),
                };
                downloads.running = Some((name, progress));
            }
            Some("running") | Some("queued") => downloads.waiting += 1,
            Some("failed") => downloads.failed += 1,
            _ => {}
        }
    }
    Some(downloads)
}

fn tray_menu(app: &AppHandle, downloads: &Downloads) -> tauri::Result<Menu<Wry>> {
    let menu = Menu::new(app)?;
    let line = |id: &str, text: String, enabled: bool| MenuItem::with_id(app, id, text, enabled, None::<&str>);
    if let Some((name, progress)) = &downloads.running {
        let what = if name.is_empty() { "Downloading".to_string() } else { format!("Downloading “{name}”") };
        let text = if progress.is_empty() { what } else { format!("{what} — {progress}") };
        menu.append(&line("status", text, false)?)?;
    }
    if downloads.waiting > 0 {
        let text = if downloads.running.is_some() {
            format!("{} more waiting", downloads.waiting)
        } else {
            format!("{} waiting", downloads.waiting)
        };
        menu.append(&line("waiting", text, false)?)?;
    }
    if downloads.failed > 0 {
        let text = format!("{} couldn't finish", plural(downloads.failed, "download", "downloads"));
        menu.append(&line("open-failed", text, true)?)?;
    }
    if downloads == &Downloads::default() {
        menu.append(&line("status", "No downloads".into(), false)?)?;
    }
    menu.append(&PredefinedMenuItem::separator(app)?)?;
    menu.append(&line("open", "Open Magpie".into(), true)?)?;
    menu.append(&line("settings", "Settings…".into(), true)?)?;
    menu.append(&PredefinedMenuItem::separator(app)?)?;
    menu.append(&line("quit", "Quit Magpie".into(), true)?)?;
    Ok(menu)
}

/// The menu bar shows how far the running download is beside the icon.
fn show_downloads(app: &AppHandle, downloads: &Downloads) {
    let Some(tray) = app.tray_by_id(TRAY) else { return };
    if let Ok(menu) = tray_menu(app, downloads) {
        let _ = tray.set_menu(Some(menu));
    }
    let title = downloads.running.as_ref().map(|(_, progress)| {
        if progress.is_empty() { "…".to_string() } else { progress.clone() }
    });
    let _ = tray.set_title(title);
}

fn watch_downloads(app: AppHandle, shared: Arc<Mutex<Downloads>>) {
    thread::spawn(move || {
        let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(3)).build();
        let mut token = None;
        let mut shown: Option<Downloads> = None;
        loop {
            if let Some(now) = read_downloads(&agent, &mut token) {
                if shown.as_ref() != Some(&now) {
                    *shared.lock().unwrap() = now.clone();
                    let (handle, copy) = (app.clone(), now.clone());
                    let _ = app.run_on_main_thread(move || show_downloads(&handle, &copy));
                    shown = Some(now);
                }
            }
            thread::sleep(Duration::from_millis(1500));
        }
    });
}

/// Quitting stops unfinished downloads until Magpie opens again, so it asks first.
fn quit(app: &AppHandle, downloads: &Downloads) {
    let unfinished = downloads.unfinished();
    if unfinished == 0 {
        app.exit(0);
        return;
    }
    let message = if unfinished == 1 {
        "A download hasn't finished. Magpie finishes it the next time it opens.".to_string()
    } else {
        format!("{unfinished} downloads haven't finished. Magpie finishes them the next time it opens.")
    };
    let handle = app.clone();
    app.dialog()
        .message(message)
        .title("Quit Magpie?")
        .kind(MessageDialogKind::Warning)
        .buttons(MessageDialogButtons::OkCancelCustom("Quit".into(), "Cancel".into()))
        .show(move |yes| {
            if yes {
                handle.exit(0);
            }
        });
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let child: Arc<Mutex<Option<Child>>> = Arc::new(Mutex::new(None));
    let for_exit = child.clone();
    let downloads: Arc<Mutex<Downloads>> = Arc::new(Mutex::new(Downloads::default()));
    let launched_hidden = std::env::args().any(|arg| arg == HIDDEN_ARG);

    #[allow(unused_mut)]
    let mut app = tauri::Builder::default()
        // Must be first: a second launch focuses the running window instead.
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| show_main(app)))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        // Restores the library window's size and position only; whether it
        // shows is decided below. Settings opens centred, at its own size.
        .plugin(
            tauri_plugin_window_state::Builder::default()
                .with_state_flags(
                    tauri_plugin_window_state::StateFlags::all()
                        & !tauri_plugin_window_state::StateFlags::VISIBLE,
                )
                .with_denylist(&[SETTINGS, YOUTUBE])
                .build(),
        )
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            Some(vec![HIDDEN_ARG]),
        ))
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .invoke_handler(tauri::generate_handler![open_settings, open_youtube, open_safari_extensions])
        // macOS's standard app menu with Settings… in it, except ⌘Q closes the
        // window and Magpie stays in the menu bar. Quitting is in the menu bar
        // icon's menu.
        .menu(|handle| {
            let menu = Menu::default(handle)?;
            if let Some(app_menu) = menu.items()?.first().and_then(|item| item.as_submenu().cloned()) {
                let items = app_menu.items()?;
                // The default app menu ends with the system Quit, which ends the app at once.
                if items.last().is_some_and(|item| item.as_predefined_menuitem().is_some()) {
                    app_menu.remove_at(items.len() - 1)?;
                    app_menu.append(&MenuItem::with_id(handle, "close-window", "Close Window", true, Some("CmdOrCtrl+Q"))?)?;
                }
                // About Magpie, Check for Updates…, a line, then Settings…, as in every Mac app.
                app_menu.insert(&MenuItem::with_id(handle, "check-updates", "Check for Updates…", true, None::<&str>)?, 1)?;
                app_menu.insert(&MenuItem::with_id(handle, "settings", "Settings…", true, Some("CmdOrCtrl+,"))?, 3)?;
                app_menu.insert(&PredefinedMenuItem::separator(handle)?, 4)?;
            }
            Ok(menu)
        })
        .setup(move |app| {
            // Open at login, so the Stash buttons always work: turned on once,
            // the first time Magpie runs. After that it is the person's choice
            // (Settings → Open at Login), never forced back on.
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
            let for_menu = downloads.clone();
            TrayIconBuilder::with_id(TRAY)
                .icon(tauri::include_image!("icons/tray-template.png"))
                .icon_as_template(true)
                .tooltip("Magpie")
                .menu(&tray_menu(app.handle(), &Downloads::default())?)
                .show_menu_on_left_click(true)
                // Called for the app menu's items too, not only this menu's.
                .on_menu_event(move |app, event| match event.id.as_ref() {
                    "open" | "open-failed" => show_main(app),
                    "settings" => show_settings(app, None),
                    "check-updates" => {
                        show_main(app);
                        let _ = app.emit_to("main", "check-updates", ());
                    }
                    "quit" => {
                        let now = for_menu.lock().unwrap().clone();
                        quit(app, &now);
                    }
                    "close-window" => {
                        let focused = app.webview_windows().into_values().find(|w| w.is_focused().unwrap_or(false));
                        if let Some(window) = focused {
                            let _ = window.close();
                        }
                    }
                    _ => {}
                })
                .build(app)?;
            watch_downloads(app.handle().clone(), downloads.clone());
            Ok(())
        })
        // Closing the library window hides it; the app keeps serving the Stash
        // buttons. Closing Settings closes it.
        .on_window_event(|window, event| match event {
            WindowEvent::CloseRequested { api, .. } if window.label() == "main" => {
                api.prevent_close();
                let _ = window.hide();
                to_menu_bar(window.app_handle(), "main");
            }
            WindowEvent::Destroyed if window.label() == SETTINGS => to_menu_bar(window.app_handle(), SETTINGS),
            WindowEvent::Destroyed if window.label() == YOUTUBE => to_menu_bar(window.app_handle(), YOUTUBE),
            _ => {}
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
