"""Local watchdog process manager wrapping watchdog.py without altering its CLI."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any

IS_FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parents[1]
PROJECT_ROOT = Path(getattr(sys, "_MEIPASS", APP_DIR)).resolve()
if str(PROJECT_ROOT) not in sys.path:
  sys.path.insert(0, str(PROJECT_ROOT))

from colab_mcp.colab_mcp_proxy import DATA_DIR

DEFAULT_WATCHDOG_SCRIPT = PROJECT_ROOT / "watchdog" / "watchdog.py"
DEFAULT_LOG_PATH = DATA_DIR / "watchdog.log"
DEFAULT_PID_PATH = DATA_DIR / "watchdog.pid"


def is_pid_alive(pid: int | None) -> bool:
  """Check whether a local OS process is running (cross-platform Windows/POSIX)."""
  if not pid or pid <= 0:
    return False
  if os.name == "nt":
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
      return False
    try:
      exit_code = ctypes.c_ulong()
      ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
      return bool(ok) and exit_code.value == STILL_ACTIVE
    finally:
      kernel32.CloseHandle(handle)
  try:
    os.kill(int(pid), 0)
    return True
  except OSError:
    return False


class WatchdogManager:
  """Starts, stops, and inspects the local Colab idle shutdown watchdog."""

  def __init__(
      self,
      script_path: Path = DEFAULT_WATCHDOG_SCRIPT,
      log_path: Path = DEFAULT_LOG_PATH,
      pid_path: Path = DEFAULT_PID_PATH,
      mcp_url: str | None = None,
      token_path: Path | None = None,
  ) -> None:
    self.script_path = script_path
    self.log_path = log_path
    self.pid_path = pid_path
    self.mcp_url = mcp_url
    self.token_path = token_path
    self._lock = threading.Lock()
    self._proc: subprocess.Popen[str] | None = None
    self._meta: dict[str, Any] = {}
    self._log_summary_cache: tuple[int, int, str | None] | None = None

  def _read_pid_file(self) -> int | None:
    if not self.pid_path.exists():
      return None
    try:
      return int(self.pid_path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
      return None

  def _read_tail_chunk(self, max_bytes: int = 32768) -> list[str]:
    if not self.log_path.exists():
      return []
    try:
      size = self.log_path.stat().st_size
      with self.log_path.open("rb") as f:
        if size > max_bytes:
          f.seek(size - max_bytes)
        data = f.read().decode("utf-8", errors="replace")
      return data.splitlines()
    except OSError:
      return []

  def _latest_log_summary(self) -> str | None:
    try:
      st = self.log_path.stat()
    except OSError:
      self._log_summary_cache = None
      return None
    cached = self._log_summary_cache
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
      return cached[2]
    lines = self._read_tail_chunk(16384)
    summary: str | None = None
    if lines:
      for line in reversed(lines[-20:]):
        if any(tag in line for tag in ("IDLE (", "ACTIVE (", "UNREACHABLE (", "Idle threshold")):
          summary = line
          break
      if summary is None:
        summary = lines[-1]
    self._log_summary_cache = (st.st_mtime_ns, st.st_size, summary)
    return summary

  def _looks_like_watchdog_process(self, pid: int) -> bool:
    """Verify PID actually belongs to a ColabStudio/Python watchdog before killing."""
    if os.name == "nt":
      try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"(Get-CimInstance Win32_Process -Filter 'ProcessId = {int(pid)}').CommandLine",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        cmdline = (proc.stdout or "").lower()
        return "watchdog" in cmdline
      except Exception:
        return False
    try:
      cmdline_file = Path(f"/proc/{int(pid)}/cmdline")
      if cmdline_file.exists():
        return "watchdog" in cmdline_file.read_bytes().decode("utf-8", errors="ignore").lower()
    except OSError:
      pass
    return True

  def status(self) -> dict[str, Any]:
    with self._lock:
      pid: int | None = None
      running = False
      if self._proc is not None and self._proc.poll() is None:
        pid = self._proc.pid
        running = True
      else:
        file_pid = self._read_pid_file()
        if is_pid_alive(file_pid):
          pid = file_pid
          running = True
        else:
          self._proc = None

      return {
          "running": running,
          "pid": pid,
          "mode": self._meta.get("mode") if running else None,
          "runtime": self._meta.get("runtime") if running else None,
          "target_url": self._meta.get("target_url") if running else None,
          "idle_minutes": self._meta.get("idle_minutes") if running else None,
          "poll_seconds": self._meta.get("poll_seconds") if running else None,
          "started_at": self._meta.get("started_at") if running else None,
          "latest_log": self._latest_log_summary(),
      }

  def _stop_unlocked(self) -> bool:
    stopped = False
    pids: list[int] = []
    if self._proc is not None and self._proc.poll() is None:
      pids.append(self._proc.pid)
    file_pid = self._read_pid_file()
    if file_pid and file_pid not in pids:
      pids.append(file_pid)

    if self._proc is not None and self._proc.poll() is None:
      self._proc.terminate()
      try:
        self._proc.wait(timeout=4)
      except subprocess.TimeoutExpired:
        self._proc.kill()
      stopped = True
    elif file_pid and is_pid_alive(file_pid) and self._looks_like_watchdog_process(file_pid):
      if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(file_pid), "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
      else:
        import signal

        try:
          os.kill(file_pid, signal.SIGTERM)
        except OSError:
          pass
      stopped = True

    self._proc = None
    self._meta = {}
    if self.pid_path.exists():
      try:
        self.pid_path.unlink()
      except OSError:
        pass
    return stopped

  def stop(self) -> dict[str, Any]:
    with self._lock:
      stopped = self._stop_unlocked()
    return {"stopped": stopped, "status": self.status()}

  def _build_watchdog_command(
      self,
      *,
      mode: str,
      runtime: str,
      target_url: str,
      idle_minutes: float,
      poll_seconds: float,
  ) -> list[str]:
    if getattr(sys, "frozen", False):
      exe_path = Path(sys.executable).resolve()
      cli_exe = exe_path.parent / "ColabStudioCLI.exe"
      if cli_exe.exists():
        prefix = [str(cli_exe), "watchdog"]
      else:
        prefix = [str(exe_path), "--watchdog"]
    else:
      prefix = [sys.executable, str(self.script_path)]

    cmd = [
        *prefix,
        "--mode",
        mode,
        "--runtime",
        runtime,
        "--target-url",
        target_url.rstrip("/"),
        "--idle-minutes",
        str(idle_minutes),
        "--poll-seconds",
        str(poll_seconds),
        "--log-file",
        str(self.log_path),
        "--pid-file",
        str(self.pid_path),
    ]
    if self.mcp_url:
      cmd.extend(["--mcp-url", self.mcp_url])
    if self.token_path:
      cmd.extend(["--token-path", str(self.token_path)])
    return cmd

  def start(
      self,
      *,
      mode: str,
      runtime: str,
      target_url: str,
      idle_minutes: float = 15.0,
      poll_seconds: float = 30.0,
      agent_token: str = "",
  ) -> dict[str, Any]:
    with self._lock:
      self._stop_unlocked()
      self.log_path.parent.mkdir(parents=True, exist_ok=True)
      self.pid_path.parent.mkdir(parents=True, exist_ok=True)

      cmd = self._build_watchdog_command(
          mode=mode,
          runtime=runtime,
          target_url=target_url,
          idle_minutes=idle_minutes,
          poll_seconds=poll_seconds,
      )

      env = os.environ.copy()
      if agent_token:
        env["COLABSTUDIO_AGENT_TOKEN"] = agent_token
      creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
      self._proc = subprocess.Popen(
          cmd,
          env=env,
          stdout=subprocess.DEVNULL,
          stderr=subprocess.DEVNULL,
          creationflags=creationflags,
      )
      self._meta = {
          "mode": mode,
          "runtime": runtime,
          "target_url": target_url.rstrip("/"),
          "idle_minutes": idle_minutes,
          "poll_seconds": poll_seconds,
          "started_at": time.time(),
      }
      time.sleep(0.25)
      if self._proc.poll() is not None:
        raise RuntimeError(f"Watchdog 启动后立即退出 (code={self._proc.returncode})，请检查 watchdog.log")
    return self.status()

  def tail_logs(self, lines: int = 120) -> str:
    all_lines = self._read_tail_chunk(131072)
    if not all_lines:
      return ""
    return "\n".join(all_lines[-max(1, min(1000, lines)) :])
