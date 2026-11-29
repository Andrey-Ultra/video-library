import Foundation

@main struct AudioTrackChecks {
  static func video(_ metadata: String) throws -> Video {
    try JSONDecoder().decode(Video.self, from: Data("""
      {"id":1,"path":"/sample.mov","fingerprint":"same","metadata":\(metadata),"stages":[]}
      """.utf8))
  }
  static func observation(_ payload: String, kind: String = "speech") throws -> Observation {
    try JSONDecoder().decode(Observation.self, from: Data("""
      {"id":"test","video_id":1,"kind":"\(kind)","text":"words","start_s":0,"end_s":1,"payload":\(payload)}
      """.utf8))
  }
  static func main() throws {
    let multiple = try video("""
      {"has_audio":true,"audio_tracks":[{"index":0,"stream_index":1,"title":"Game"},
       {"index":1,"stream_index":4,"title":"Microphone"}]}
      """)
    precondition(multiple.audioTracks.map(\.id) == [0, 1])
    precondition(multiple.audioTracks.map(\.label) == ["Track 1 · Game", "Track 2 · Microphone"])
    let voice = try observation(#"{"audio_track":1,"audio_track_title":"Voice"}"#)
    precondition(voice.speechTrackIndex == 1)
    precondition(voice.speechTrackLabel(in: multiple.audioTracks) == "Track 2 · Microphone")
    precondition(voice.speechTrackLabel(in: []) == "Track 2 · Voice")
    let legacy = try video(#"{"has_audio":true}"#)
    precondition(legacy.audioTracks == [SpeechAudioTrack(id: 0, title: "")])
    let oldSpeech = try observation("{}")
    let ocr = try observation("{}", kind: "ocr")
    let silent = try video(#"{"has_audio":false}"#)
    let explicitEmpty = try video(#"{"has_audio":true,"audio_tracks":[]}"#)
    precondition(oldSpeech.speechTrackLabel(in: legacy.audioTracks) == "Track 1")
    precondition(ocr.speechTrackIndex == nil)
    precondition(silent.audioTracks.isEmpty && explicitEmpty.audioTracks.isEmpty)
    let unusual = try video("""
      {"audio_tracks":[{"index":1},{"index":0,"title":"   "},{"index":1,"title":"duplicate"},
      {"index":-1},{"index":1.5},{"index":true}]}
      """)
    precondition(unusual.audioTracks.map(\.label) == ["Track 1", "Track 2"])
    let first = ClipObservationQuery(kind: "speech", query: "hello", audioTrack: 0)
    let second = ClipObservationQuery(kind: "speech", query: "hello", audioTrack: 1)
    let all = ClipObservationQuery(kind: "speech", query: "hello")
    precondition(first != second && first != all)
    precondition(first.parameters(offset: 40)["audio_track"] == "0")
    precondition(second.parameters(offset: 0)["offset"] == "0")
    precondition(all.parameters(offset: 0)["audio_track"] == nil)
    precondition(ClipObservationQuery(kind: "window", query: "hello", audioTrack: 1).parameters(offset: 0)["audio_track"] == nil)
    print("PASS: audio ordinals, track labels, legacy metadata and filtered pagination")
  }
}
