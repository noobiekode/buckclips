"""Facts about a media file, as reported by ffprobe."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class VideoStream(BaseModel):
    """The primary video stream."""

    model_config = ConfigDict(extra="forbid")

    index: int
    codec: str
    width: int = Field(description="Display width after applying rotation.")
    height: int = Field(description="Display height after applying rotation.")
    fps: float = Field(description="Average frame rate.")
    rotation: int = Field(0, description="Rotation metadata in degrees (0/90/180/270).")
    variable_frame_rate: bool = Field(
        False,
        description="True when nominal and average frame rates differ; OBS/Twitch captures "
        "often are. Code must use timestamps, never frame_index / fps.",
    )


class AudioStream(BaseModel):
    """One audio stream."""

    model_config = ConfigDict(extra="forbid")

    index: int
    codec: str
    channels: int
    sample_rate: int
    language: str | None = None
    title: str | None = None
    is_default: bool = False
    # Commentary / dub / description tracks must not be picked as the main audio;
    # picking an auto-dub track gives wrong-language clips.
    is_secondary: bool = Field(False, description="Commentary, dub, or audio-description track.")


class MediaInfo(BaseModel):
    """Summary of a media file."""

    model_config = ConfigDict(extra="forbid")

    path: str
    duration: float = Field(description="Duration in seconds.")
    format_name: str
    size_bytes: int | None = None
    video: VideoStream | None = None
    audio: list[AudioStream] = Field(default_factory=list)

    def main_audio(self) -> AudioStream | None:
        """Pick the audio stream to analyse and render.

        Preference: default disposition, then first non-secondary, then first.
        """
        if not self.audio:
            return None
        primary = [a for a in self.audio if not a.is_secondary]
        for stream in primary:
            if stream.is_default:
                return stream
        return primary[0] if primary else self.audio[0]
