import Foundation

/// Audio ordinals match FFmpeg's 0:a:<index>, independently of stream layout.
struct SpeechAudioTrack: Identifiable, Equatable {
  let id: Int
  let title: String
  var label: String {
    let name = title.trimmingCharacters(in: .whitespacesAndNewlines)
    return name.isEmpty ? "Track \(id + 1)" : "Track \(id + 1) · \(name)"
  }
}

private extension JSONValue {
  var audioOrdinal: Int? {
    guard case .number(let value) = self, value.isFinite,
      value >= 0, value < Double(Int.max), value.rounded(.towardZero) == value else { return nil }
    return Int(value)
  }
}

extension Video {
  var audioTracks: [SpeechAudioTrack] {
    if case .array(let values) = metadata["audio_tracks"] {
      var seen = Set<Int>()
      return values.compactMap { value in
        guard let index = value["index"].audioOrdinal, seen.insert(index).inserted else { return nil }
        return SpeechAudioTrack(id: index, title: value["title"].string)
      }.sorted { $0.id < $1.id }
    }
    // Existing indexes transcribed the first stream and did not store track metadata.
    return metadata["has_audio"].bool ? [SpeechAudioTrack(id: 0, title: "")] : []
  }
}

extension Observation {
  var speechTrackIndex: Int? {
    kind == "speech" ? (payload["audio_track"].audioOrdinal ?? 0) : nil
  }
  func speechTrackLabel(in tracks: [SpeechAudioTrack]) -> String? {
    guard let index = speechTrackIndex else { return nil }
    return tracks.first { $0.id == index }?.label
      ?? SpeechAudioTrack(id: index, title: payload["audio_track_title"].string).label
  }
}

/// Track changes form a new listing: pagination must never append another track.
struct ClipObservationQuery: Equatable {
  let kind: String
  let query: String
  let audioTrack: Int?
  init(kind: String, query: String, audioTrack: Int? = nil) {
    self.kind = kind
    self.query = query
    self.audioTrack = kind == "speech" ? audioTrack.flatMap { $0 >= 0 ? $0 : nil } : nil
  }
  func parameters(offset: Int, limit: Int = 40) -> [String: String] {
    var result = ["kind": kind, "q": query, "offset": String(offset), "limit": String(limit)]
    if let audioTrack { result["audio_track"] = String(audioTrack) }
    return result
  }
}
