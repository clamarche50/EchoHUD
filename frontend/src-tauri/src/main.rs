#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod managed;

use tauri::{
    menu::MenuBuilder, tray::TrayIconBuilder, Emitter, LogicalSize, Manager, PhysicalPosition,
    WebviewWindow,
};

fn place(window: &WebviewWindow, height: u32, expanded: bool) -> tauri::Result<()> {
    if let Some(monitor) = window.current_monitor()?.or(window.primary_monitor()?) {
        let scale = monitor.scale_factor();
        let area = monitor.work_area();
        let margin = 12.0;
        let width = f64::min(
            if expanded { 580.0 } else { 380.0 },
            (area.size.width as f64 / scale - margin).max(1.0),
        );
        let available_height = (area.size.height as f64 / scale - 16.0).max(1.0);
        let height = f64::min(height.max(118) as f64, available_height);
        window.set_size(LogicalSize::new(width, height))?;
        let frame = window.outer_size()?;
        let inset = (margin * scale).round() as u32;
        let x = area.position.x + area.size.width.saturating_sub(frame.width + inset) as i32;
        let y = area.position.y + area.size.height.saturating_sub(frame.height + inset) as i32;
        window.set_position(PhysicalPosition::new(x, y))?;
    }
    Ok(())
}

#[tauri::command]
fn allow_source_focus(pid: u32) {
    // A user click put the HUD in the foreground. Allow the keyboard helper in
    // the backend to restore the source window before rechecking the selection.
    #[cfg(windows)]
    {
        #[link(name = "user32")]
        extern "system" {
            fn AllowSetForegroundWindow(process_id: u32) -> i32;
        }
        if pid > 0 && pid != u32::MAX {
            unsafe {
                AllowSetForegroundWindow(pid);
            }
        }
    }
    #[cfg(not(windows))]
    let _ = pid;
}

#[tauri::command]
fn set_hud_visible(window: WebviewWindow, visible: bool) -> Result<(), String> {
    if visible {
        window.show()
    } else {
        window.hide()
    }
    .map_err(|err| err.to_string())
}

#[tauri::command]
fn resize_hud(window: WebviewWindow, height: u32, expanded: bool) -> Result<(), String> {
    place(&window, height, expanded).map_err(|err| err.to_string())
}

fn main() {
    tauri::Builder::default()
        .manage(managed::Startup::default())
        .invoke_handler(tauri::generate_handler![
            resize_hud,
            set_hud_visible,
            allow_source_focus,
            managed::startup_status
        ])
        .setup(|app| {
            let window = app
                .get_webview_window("hud")
                .expect("configured HUD window");
            place(&window, 118, false)?;
            window.show()?;
            managed::start(app.handle().clone())?;
            let menu = MenuBuilder::new(app)
                .text("show", "Show HUD")
                .text("listen", "Listen Now")
                .text("mute", "Mute/Unmute")
                .text("pause", "Pause/Resume Everything")
                .text("settings", "Settings")
                .separator()
                .text("quit", "Quit")
                .build()?;
            TrayIconBuilder::new()
                .icon(
                    app.default_window_icon()
                        .expect("configured app icon")
                        .clone(),
                )
                .tooltip("EchoHUD")
                .menu(&menu)
                .on_tray_icon_event(|tray, event| {
                    if matches!(event, tauri::tray::TrayIconEvent::Enter { .. }) {
                        let _ = tray.app_handle().emit("tray-action", "prepare-listen");
                    }
                })
                .on_menu_event(|app, event| {
                    let action = event.id().as_ref();
                    if action == "quit" {
                        app.exit(0);
                    } else {
                        if matches!(action, "show" | "settings" | "listen") {
                            if let Some(window) = app.get_webview_window("hud") {
                                let _ = window.show();
                            }
                        }
                        let _ = app.emit("tray-action", action);
                    }
                })
                .build(app)?;
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("failed to run EchoHUD");
}
