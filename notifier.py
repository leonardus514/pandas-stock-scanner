# notifier.py
import platform
import subprocess
import threading


def _windows_message_box(title: str, message: str):
    import ctypes

    MB_OK = 0x0
    MB_ICONINFORMATION = 0x40
    MB_TOPMOST = 0x00040000
    MB_SETFOREGROUND = 0x00010000

    ctypes.windll.user32.MessageBoxW(
        0,
        message,
        title,
        MB_OK | MB_ICONINFORMATION | MB_TOPMOST | MB_SETFOREGROUND,
    )


def notify(title: str, message: str, timeout: int = 5):
    """
    Cross-platform-ish notification helper.

    Windows:
      - Shows a native MessageBox that comes to the front and stays
        until you click OK (cannot miss it).

    macOS:
      - Uses osascript to show a notification.

    Linux:
      - Uses notify-send (libnotify).

    Always falls back to printing to console if everything else fails.
    """
    system = platform.system()

    try:
        if system == "Windows":
            # Run the MessageBox in a separate thread so it doesn't block your scanner loop
            t = threading.Thread(
                target=_windows_message_box,
                args=(title, message),
                daemon=False,   # non-daemon: process stays alive until box is closed
            )
            t.start()
            return

        elif system == "Darwin":  # macOS
            script = f'display notification "{message}" with title "{title}"'
            subprocess.run(["osascript", "-e", script], check=False)
            return

        elif system == "Linux":
            subprocess.run(["notify-send", title, message], check=False)
            return

    except Exception as e:
        print(f"[notify] Error sending notification: {e!r}")

    # Last-resort fallback
    print(f"[NOTIFY] {title}: {message}")
