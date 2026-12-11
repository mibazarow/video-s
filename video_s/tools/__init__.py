"""VIDEO-S tool registry. Three core tools in M0, plus two optional vision tools."""

from video_s.tools.frames import grab_frames
from video_s.tools.probe import probe_source
from video_s.tools.transcribe import transcribe
from video_s.tools.transcript_io import read_transcript
from video_s.tools.vision import vision_check

TOOLS = {
    "probe_source": probe_source,
    "transcribe": transcribe,
    "read_transcript": read_transcript,
}

VISION_TOOLS = {
    "grab_frames": grab_frames,
    "vision_check": vision_check,
}
