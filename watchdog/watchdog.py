"""Local idle watchdog that automatically deletes a Colab runtime when ComfyUI or llama.cpp is idle."""

from __future__ import annotations

import argparse
import atexit
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
  sys.path.insert(0, str(PROJECT_ROOT))

import httpx

from colab_mcp.colab_mcp_proxy import (
    DATA_DIR,
    DEFAULT_MCP_URL,
    DEFAULT_TOKEN_PATH,
    TokenManager,
    iter_sse_events,
    resolve_httpx_proxy,
)

DEFAULT_LOG_PATH = DATA_DIR / "watchdog.log"
DEFAULT_PID_PATH = DATA_DIR / "watchdog.pid"


class Logger:
  """Writes timestamped log lines to file and stdout (safe under pythonw.exe)."""

  def __init__(self, log_path: Path, mirror_stdout: bool = True) -> None:
    self.log_path = log_path
    self.mirror_stdout = mirror_stdout

  def log(self, message: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {message}"
    self.log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
      if self.log_path.exists() and self.log_path.stat().st_size > 5 * 1024 * 1024:
        backup = self.log_path.with_suffix(self.log_path.suffix + ".1")
        try:
          os.replace(self.log_path, backup)
        except OSError:
          pass
    except OSError:
      pass
    with self.log_path.open("a", encoding="utf-8") as f:
      f.write(line + "\n")
      f.flush()
    if self.mirror_stdout and sys.stdout is not None:
      sys.stdout.write(line + "\n")
      sys.stdout.flush()


def _make_client(target_url: str) -> httpx.Client:
  return httpx.Client(
      proxy=resolve_httpx_proxy(target_url),
      timeout=httpx.Timeout(connect=10.0, read=20.0, write=10.0, pool=10.0),
  )


def _request_with_reconnect(
    client_box: list[httpx.Client], url: str, headers: dict[str, str] | None = None
) -> httpx.Response:
  for attempt in range(2):
    try:
      return client_box[0].get(url, headers=headers)
    except (httpx.ConnectError, httpx.RemoteProtocolError):
      if attempt == 0:
        client_box[0].close()
        client_box[0] = _make_client(url)
        continue
      raise
  raise RuntimeError("unreachable")


def _get_json_with_reconnect(
    client_box: list[httpx.Client], url: str, headers: dict[str, str] | None = None
) -> Any:
  resp = _request_with_reconnect(client_box, url, headers=headers)
  resp.raise_for_status()
  return resp.json()


def poll_comfyui(
    client_box: list[httpx.Client],
    comfy_url: str,
    seen_history_keys: set[str] | None,
    logger: Logger,
) -> tuple[str, set[str] | None, str]:
  """Poll ComfyUI /queue and /history; return ('active'|'idle'|'unreachable', updated_history_keys, summary)."""
  try:
    queue_data = _get_json_with_reconnect(client_box, f"{comfy_url}/queue")
    running = len(queue_data.get("queue_running") or [])
    pending = len(queue_data.get("queue_pending") or [])
  except Exception as exc:
    logger.log(f"WARN: failed to poll /queue ({exc}); pausing idle timer within grace window")
    return "unreachable", seen_history_keys, "queue_unreachable"

  history_active = False
  new_keys_count = 0
  try:
    hist_data = _get_json_with_reconnect(client_box, f"{comfy_url}/history?max_items=10")
    if isinstance(hist_data, dict):
      keys = set(str(k) for k in hist_data.keys())
      if seen_history_keys is None:
        seen_history_keys = keys
      else:
        diff = keys - seen_history_keys
        if diff:
          history_active = True
          new_keys_count = len(diff)
          seen_history_keys = seen_history_keys | diff
  except Exception as exc:
    logger.log(f"WARN: failed to poll /history ({exc})")

  is_active = (running > 0) or (pending > 0) or history_active
  summary = f"queue_running={running} queue_pending={pending} new_history={new_keys_count}"
  return ("active" if is_active else "idle"), seen_history_keys, summary


def parse_llamacpp_metrics(metrics_text: str) -> tuple[float, float]:
  """Extract total (prompt_tokens, predicted_tokens) from llama.cpp Prometheus text."""
  prompt_total = 0.0
  pred_total = 0.0
  for raw in metrics_text.splitlines():
    line = raw.strip()
    if not line or line.startswith("#"):
      continue
    parts = line.split()
    if len(parts) < 2:
      continue
    metric_name = parts[0].split("{", 1)[0]
    try:
      val = float(parts[1])
    except ValueError:
      continue
    if metric_name in ("llamacpp:prompt_tokens_total", "llamacpp_prompt_tokens_total"):
      prompt_total += val
    elif metric_name in ("llamacpp:tokens_predicted_total", "llamacpp_tokens_predicted_total"):
      pred_total += val
  return prompt_total, pred_total


def poll_llamacpp(
    client_box: list[httpx.Client],
    base_url: str,
    seen_counters: tuple[float, float] | None,
    logger: Logger,
) -> tuple[str, tuple[float, float] | None, str]:
  """Poll llama-server /slots and /metrics; return ('active'|'idle'|'unreachable', updated_counters, summary)."""
  try:
    slots_resp = _request_with_reconnect(client_box, f"{base_url}/slots")
    if slots_resp.status_code == 503:
      return "active", seen_counters, "loading_model"
    slots_resp.raise_for_status()
    slots_data = slots_resp.json()
    busy = (
        sum(1 for s in slots_data if isinstance(s, dict) and s.get("is_processing"))
        if isinstance(slots_data, list)
        else 0
    )
  except Exception as exc:
    logger.log(f"WARN: failed to poll /slots ({exc}); pausing idle timer within grace window")
    return "unreachable", seen_counters, "slots_unreachable"

  metrics_active = False
  prompt_total = seen_counters[0] if seen_counters else 0.0
  pred_total = seen_counters[1] if seen_counters else 0.0
  try:
    metrics_resp = _request_with_reconnect(client_box, f"{base_url}/metrics")
    metrics_resp.raise_for_status()
    counters = parse_llamacpp_metrics(metrics_resp.text)
    prompt_total, pred_total = counters
    if seen_counters is None:
      seen_counters = counters
    elif counters != seen_counters:
      metrics_active = True
      seen_counters = counters
  except Exception as exc:
    logger.log(f"WARN: failed to poll /metrics ({exc})")

  is_active = (busy > 0) or metrics_active
  summary = f"busy_slots={busy} prompt_tokens={int(prompt_total)} pred_tokens={int(pred_total)}"
  return ("active" if is_active else "idle"), seen_counters, summary


def poll_agent(
    client_box: list[httpx.Client],
    agent_url: str,
    seen_state: dict[str, Any] | None,
    logger: Logger,
    agent_token: str = "",
) -> tuple[str, dict[str, Any] | None, str]:
  """Poll ColabStudio Agent /metrics to observe ComfyUI, llama.cpp, downloads, nodes_sync and GPU."""
  headers = {"X-Agent-Token": agent_token} if agent_token else None
  try:
    data = _get_json_with_reconnect(client_box, f"{agent_url}/metrics", headers=headers)
  except Exception as exc:
    logger.log(f"WARN: failed to poll Agent /metrics ({exc}); pausing idle timer within grace window")
    return "unreachable", seen_state, "agent_unreachable"

  comfy = data.get("comfyui") or {}
  comfy_h = comfy.get("health") or {}
  c_running = int(comfy_h.get("queue_running") or 0)
  c_pending = int(comfy_h.get("queue_pending") or 0)
  c_installing = bool(comfy.get("installing"))

  llama = data.get("llamacpp") or {}
  llama_h = llama.get("health") or {}
  l_busy = int(llama_h.get("busy_slots") or 0)
  l_loading = bool(llama_h.get("loading"))
  l_installing = bool(llama.get("installing"))
  l_tokens = (int(llama_h.get("prompt_tokens") or 0), int(llama_h.get("pred_tokens") or 0))
  prev_tokens = (seen_state or {}).get("llama_tokens")
  tokens_changed = prev_tokens is not None and prev_tokens != l_tokens

  dl = data.get("downloads") or {}
  dl_active = int(dl.get("active_count") or 0) + int(dl.get("queued_count") or 0)

  nodes_sync = data.get("nodes_sync") or {}
  nodes_running = bool(nodes_sync.get("running"))

  gpu = data.get("gpu") or {}
  gpu_util = float(gpu.get("utilization_gpu") or 0.0)

  next_state = {"llama_tokens": l_tokens}
  is_active = (
      c_running > 0
      or c_pending > 0
      or c_installing
      or l_busy > 0
      or l_loading
      or l_installing
      or tokens_changed
      or dl_active > 0
      or nodes_running
      or gpu_util >= 15.0
  )
  summary = (
      f"comfy={c_running}/{c_pending} llama_busy={l_busy} "
      f"downloads={dl_active} nodes_sync={int(nodes_running)} gpu={gpu_util:.0f}%"
  )
  return ("active" if is_active else "idle"), next_state, summary


def _mcp_post(
    client: httpx.Client,
    mcp_url: str,
    token_manager: TokenManager,
    session_id: str | None,
    payload: dict[str, Any],
) -> tuple[int, str | None, dict[str, Any] | None, str]:
  for auth_attempt in range(2):
    token, quota_project = token_manager.get_auth_context(force_refresh=(auth_attempt == 1))
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {token}",
    }
    if quota_project:
      headers["x-goog-user-project"] = quota_project
    if session_id:
      headers["Mcp-Session-Id"] = session_id

    retry_auth = False
    for net_attempt in range(3):
      try:
        with client.stream("POST", mcp_url, json=payload, headers=headers) as resp:
          new_session_id = resp.headers.get("mcp-session-id") or session_id
          if resp.status_code == 401 and auth_attempt == 0:
            retry_auth = True
            break
          if resp.status_code >= 400:
            return resp.status_code, new_session_id, None, resp.read().decode("utf-8", errors="replace")
          if "id" not in payload or resp.status_code in (202, 204):
            resp.read()
            return resp.status_code, new_session_id, None, ""
          content_type = resp.headers.get("content-type", "").lower()
          if "text/event-stream" in content_type:
            last_obj: dict[str, Any] | None = None
            for evt in iter_sse_events(resp):
              evt = evt.strip()
              if evt:
                last_obj = json.loads(evt)
            return resp.status_code, new_session_id, last_obj, ""
          body = resp.read().decode("utf-8", errors="replace").strip()
          return resp.status_code, new_session_id, (json.loads(body) if body else None), ""
      except (httpx.ConnectError, httpx.RemoteProtocolError):
        if net_attempt == 2:
          raise
        time.sleep(0.5)
    if not retry_auth:
      break
  raise RuntimeError("Unexpected auth retry exit")


def delete_colab_runtime(
    mcp_url: str, token_path: Path, runtime_name: str, logger: Logger
) -> dict[str, Any] | None:
  """Invoke Colab MCP delete_runtime for the given runtime name."""
  tm = TokenManager(token_path=token_path)
  with httpx.Client(
      proxy=resolve_httpx_proxy(mcp_url),
      timeout=httpx.Timeout(connect=15.0, read=60.0, write=15.0, pool=15.0),
  ) as client:
    status, session_id, _, err = _mcp_post(
        client,
        mcp_url,
        tm,
        None,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "colab-idle-watchdog", "version": "1.0.0"},
            },
        },
    )
    if status >= 400:
      raise RuntimeError(f"MCP initialize failed (HTTP {status}): {err}")

    _mcp_post(
        client,
        mcp_url,
        tm,
        session_id,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
    )

    status, _, resp_obj, err = _mcp_post(
        client,
        mcp_url,
        tm,
        session_id,
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "delete_runtime",
                "arguments": {"name": runtime_name, "allowMissing": True},
            },
        },
    )
    if status >= 400:
      raise RuntimeError(f"MCP delete_runtime failed (HTTP {status}): {err}")
    logger.log(f"delete_runtime response: {json.dumps(resp_obj, ensure_ascii=False)}")
    return resp_obj


def _cleanup_pid(pid_path: Path, expected_pid: int) -> None:
  try:
    if pid_path.exists() and pid_path.read_text(encoding="utf-8").strip() == str(expected_pid):
      pid_path.unlink()
  except OSError:
    pass


def has_canvas_work(db_path: Path, runtime: str, target_url: str, uncertain_max_age_sec: float = 900.0) -> bool:
  """Keep the runtime until local generation and artifact transfer have finished."""
  import sqlite3
  if not db_path.is_file():
    return False
  try:
    with sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1) as conn:
      conn.row_factory = sqlite3.Row
      if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='studio_runs'").fetchone():
        return False
      cols = {r["name"] for r in conn.execute("PRAGMA table_info(studio_runs)").fetchall()}
      ts_expr = "COALESCE(NULLIF(r.updated_at, ''), r.created)" if "updated_at" in cols else "r.created"
      rows = conn.execute(
          f"""SELECT r.state, {ts_expr} AS ts FROM studio_runs r JOIN instances i ON i.id=r.instance
             WHERE (i.runtime_name=? OR i.comfy_url=? OR i.llama_url=? OR i.agent_url=?)
               AND r.state IN ('queued','submitting','running','uncertain')""",
          (runtime, target_url, target_url, target_url),
      ).fetchall()
      if not rows:
        return False
      now_ts = time.time()
      for row in rows:
        if row["state"] in ("queued", "submitting", "running"):
          return True
        if row["state"] == "uncertain":
          raw_ts = str(row["ts"] or "").strip()
          if not raw_ts:
            continue
          try:
            parsed = datetime.strptime(raw_ts, "%Y-%m-%dT%H:%M:%SZ")
            # UTC epoch comparison via calendar.timegm
            import calendar
            age = now_ts - calendar.timegm(parsed.timetuple())
            if age <= uncertain_max_age_sec:
              return True
          except ValueError:
            continue
      return False
  except sqlite3.Error:
    return True


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
  parser = argparse.ArgumentParser(description="Colab ComfyUI / llama.cpp / Agent idle auto-shutdown watchdog")
  parser.add_argument("--mode", choices=["comfyui", "llamacpp", "agent"], default="comfyui")
  parser.add_argument("--runtime", required=True, help="Colab runtime name, e.g. runtimes/r-...")
  parser.add_argument("--target-url", default=None, help="Target server base URL")
  parser.add_argument("--comfy-url", default=None, help="Deprecated alias for --target-url")
  parser.add_argument("--idle-minutes", type=float, default=15.0, help="Idle minutes before delete")
  parser.add_argument(
      "--unreachable-grace-minutes",
      type=float,
      default=None,
      help="Max minutes to wait while target is continuously unreachable before releasing runtime",
  )
  parser.add_argument("--poll-seconds", type=float, default=30.0, help="Poll interval in seconds")
  parser.add_argument("--log-file", default=str(DEFAULT_LOG_PATH), help="Log file path")
  parser.add_argument("--pid-file", default=str(DEFAULT_PID_PATH), help="PID file path")
  parser.add_argument("--mcp-url", default=os.environ.get("COLAB_MCP_URL", DEFAULT_MCP_URL))
  parser.add_argument("--token-path", default=os.environ.get("COLAB_TOKEN_PATH", str(DEFAULT_TOKEN_PATH)))
  parser.add_argument("--check-once", action="store_true", help="Poll target server once and exit")
  args = parser.parse_args(argv)
  if not (args.target_url or args.comfy_url):
    parser.error("one of --target-url or --comfy-url is required")
  return args


def _delete_until_confirmed(
    mcp_url: str, token_path: Path, runtime_name: str, poll_seconds: float, logger: Logger
) -> int:
  attempt = 0
  while True:
    try:
      delete_colab_runtime(mcp_url, token_path, runtime_name, logger)
      logger.log("Runtime deleted cleanly; watchdog exiting.")
      return 0
    except Exception as exc:
      attempt += 1
      base_backoff = min(5.0, max(0.05, poll_seconds))
      delay = min(60.0, base_backoff * (2 ** min(attempt - 1, 5)))
      logger.log(f"ERROR deleting runtime (attempt {attempt}): {exc}; retrying in {delay:.1f}s")
      time.sleep(delay)


def main(argv: list[str] | None = None) -> int:
  args = parse_args(argv)
  target_url = (args.target_url or args.comfy_url or "").rstrip("/")
  log_path = Path(args.log_file)
  pid_path = Path(args.pid_file)
  token_path = Path(args.token_path)
  agent_token = os.environ.get("COLABSTUDIO_AGENT_TOKEN", "").strip()
  logger = Logger(log_path=log_path, mirror_stdout=True)

  def _poll(client_box: list[httpx.Client], poll_state: Any) -> tuple[str, Any, str]:
    if args.mode == "llamacpp":
      return poll_llamacpp(client_box, target_url, poll_state, logger)
    if args.mode == "agent":
      return poll_agent(client_box, target_url, poll_state, logger, agent_token=agent_token)
    return poll_comfyui(client_box, target_url, poll_state, logger)

  client_box = [_make_client(target_url)]
  try:
    if args.check_once:
      status, _, summary = _poll(client_box, None)
      logger.log(f"check-once ({args.mode}): status={status} {summary}")
      return 0

    pid = os.getpid()
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    pid_path.write_text(str(pid), encoding="utf-8")
    atexit.register(_cleanup_pid, pid_path, pid)

    idle_limit_sec = args.idle_minutes * 60.0
    grace_limit_sec = (
        args.unreachable_grace_minutes * 60.0
        if args.unreachable_grace_minutes is not None
        else min(idle_limit_sec, 600.0)
    )
    logger.log(
        f"Watchdog started (mode={args.mode}, pid={pid}, runtime={args.runtime}, "
        f"target={target_url}, idle_minutes={args.idle_minutes}, "
        f"unreachable_grace_sec={grace_limit_sec:.1f}, poll_seconds={args.poll_seconds})"
    )

    last_active = time.monotonic()
    unreachable_since: float | None = None
    poll_state: Any = None

    while True:
      status, poll_state, summary = _poll(client_box, poll_state)
      db_path = Path(os.environ.get("COLABSTUDIO_DB_PATH") or log_path.parent / "colabstudio.db")
      if status != "active" and has_canvas_work(db_path, args.runtime, target_url):
        status, summary = "active", "studio_generation_or_transfer"

      now = time.monotonic()
      if status == "active":
        last_active = now
        unreachable_since = None
        logger.log(f"ACTIVE ({summary}); idle timer reset")
      elif status == "unreachable":
        if unreachable_since is None:
          unreachable_since = now
        unreach_sec = now - unreachable_since
        logger.log(
            f"UNREACHABLE ({summary}); paused_for={unreach_sec:.1f}s / {grace_limit_sec:.1f}s"
        )
        if unreach_sec >= grace_limit_sec:
          logger.log(
              f"Target unreachable for {unreach_sec:.1f}s (>= grace {grace_limit_sec:.1f}s); "
              f"calling delete_runtime for {args.runtime}"
          )
          return _delete_until_confirmed(args.mcp_url, token_path, args.runtime, args.poll_seconds, logger)
      else:
        unreachable_since = None
        idle_sec = now - last_active
        logger.log(f"IDLE ({summary}); idle={idle_sec:.1f}s / {idle_limit_sec:.1f}s")
        if idle_sec >= idle_limit_sec:
          logger.log(
              f"Idle threshold {args.idle_minutes} min reached; calling delete_runtime for {args.runtime}"
          )
          return _delete_until_confirmed(args.mcp_url, token_path, args.runtime, args.poll_seconds, logger)

      time.sleep(args.poll_seconds)
  finally:
    client_box[0].close()


if __name__ == "__main__":
  raise SystemExit(main())
