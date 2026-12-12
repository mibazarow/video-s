import subprocess
from pathlib import Path

FFMPEG = "/opt/homebrew/bin/ffmpeg"
TIMEOUT_S = 3600
MAX_SELECT_TERMS = 90


def select_filter(kept, fps):
    video = "+".join(f"between(n,{int(a)},{int(b) - 1})" for a, b in kept)
    audio = "+".join(f"between(t,{float(a) / fps:.6f},{float(b) / fps - 1e-6:.6f})" for a, b in kept)
    return (f"[0:v]select='{video}',setpts=N/FRAME_RATE/TB[vout];"
            f"[0:a]aselect='{audio}',asetpts=N/SR/TB[aout]")


def split_ranges(kept, limit=MAX_SELECT_TERMS):
    kept = [(int(a), int(b)) for a, b in kept]
    return [kept[i:i + limit] for i in range(0, len(kept), limit)]


def _encode(source, ranges, out, fps, logs):
    text = select_filter(ranges, fps)
    argv = [
        FFMPEG, "-nostdin", "-y", "-i", str(source),
        "-filter_complex", text,
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", "medium",
        "-b:v", "16000k", "-maxrate", "24000k", "-bufsize", "48000k",
        "-profile:v", "high", "-level", "5.2", "-pix_fmt", "yuv420p",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart",
        str(out),
    ]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"ffmpeg timed out after {TIMEOUT_S} s")
    logs.append(proc.stderr)
    if proc.returncode != 0:
        tail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"exit {proc.returncode}"
        raise RuntimeError(f"ffmpeg failed: {tail}")
    if not out.exists() or out.stat().st_size == 0:
        raise RuntimeError("ffmpeg produced no file")


def render_h264(source, kept, out, fps, script_path, log_path=None):
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    script_path = Path(script_path)
    script_path.parent.mkdir(parents=True, exist_ok=True)
    fps = float(fps)
    chunks = split_ranges(kept)
    if not chunks:
        raise RuntimeError("nothing to render")
    logs = []
    parts = []
    concat_path = None
    try:
        if len(chunks) == 1:
            script_path.write_text(select_filter(chunks[0], fps), encoding="utf-8")
            _encode(source, chunks[0], out, fps, logs)
        else:
            script_path.write_text(
                "\n\n".join(f"# part {i}\n{select_filter(chunk, fps)}"
                            for i, chunk in enumerate(chunks)),
                encoding="utf-8",
            )
            for i, chunk in enumerate(chunks):
                part = out.parent / f".{out.stem}.part-{i:03d}.mp4"
                parts.append(part)
                _encode(source, chunk, part, fps, logs)
            concat_path = out.parent / f".{out.stem}.concat.txt"
            concat_path.write_text(
                "".join(f"file '{p.resolve()}'\n" for p in parts),
                encoding="utf-8",
            )
            argv = [FFMPEG, "-nostdin", "-y", "-f", "concat", "-safe", "0",
                    "-i", str(concat_path), "-c", "copy", "-movflags", "+faststart", str(out)]
            try:
                proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", timeout=TIMEOUT_S)
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"ffmpeg concat timed out after {TIMEOUT_S} s")
            logs.append(proc.stderr)
            if proc.returncode != 0:
                tail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"exit {proc.returncode}"
                raise RuntimeError(f"ffmpeg concat failed: {tail}")
        if not out.exists() or out.stat().st_size == 0:
            raise RuntimeError("ffmpeg produced no file")
        return {"path": str(out), "bytes": out.stat().st_size, "parts": len(chunks)}
    finally:
        for part in parts:
            part.unlink(missing_ok=True)
        if concat_path is not None:
            concat_path.unlink(missing_ok=True)
        if log_path is not None:
            log_path = Path(log_path)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text("\n\n".join(logs), encoding="utf-8")
