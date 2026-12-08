# Static test fixture

`sample_transcript.json` and `sample_transcript.srt` are a static, hand-written
Russian lecture transcript used by the pipeline tests. They are **not** a real
recording and **not** TTS output. They exist so the pipeline can be exercised
end-to-end without whisper, network, or Resolve.

- 40 segments, ids 1..40, sorted by start
- total ~178 s, 30 fps assumed
- greeting "Здравствуйте" in segment 1
- filler "ну так вот" in several segments
- off-topic tangent around 60–100 s (segments 19–24)
- return to the topic (segment 24)
- farewell "Спасибо за внимание" in segment 40
- a 2.5 s pause between segments 20 and 21
- no identical consecutive texts
