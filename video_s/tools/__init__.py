"""VIDEO-S tool registry. Exactly three tools in M0."""

from video_s.tools.probe import probe_source
from video_s.tools.transcribe import transcribe
from video_s.tools.transcript_io import read_transcript

TOOLS = {
    "probe_source": probe_source,
    "transcribe": transcribe,
    "read_transcript": read_transcript,
}
