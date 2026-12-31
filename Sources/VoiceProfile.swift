import Foundation

/// Portable, non-executable voice preferences. No account, local path, other
/// services, task references, command permissions or automatic microphone use.
struct VoiceProfile: Codable, Equatable {
  var format = "OpenSpeaker.voice.v1"
  let wake: String
  let mode: String
  let window: Int
  let volume: Double
  let cue: Bool
  let limit: Int
  let voice: String
  let duplex: Bool

  private enum ProfileError: Error { case invalid }

  private func validate() throws {
    let words = wake.split(whereSeparator: { "、，,/;；".contains($0) })
      .map { $0.trimmingCharacters(in: .whitespaces) }
    guard format == "OpenSpeaker.voice.v1",
      (1...4).contains(words.count), wake.count <= 96,
      wake.rangeOfCharacter(from: .controlCharacters) == nil,
      words.allSatisfy({ word in
        !word.isEmpty && !word.contains("小爱同学") && word != "小爱" && word != "结束对话"
          && word.range(of: #"^(?:[㐀-鿿]{2,10}|[A-Za-z ]{3,24})$"#, options: .regularExpression)
            != nil
      }),
      ["chat", "each", "auto"].contains(mode), [30, 45, 60].contains(window),
      (0.04...0.65).contains(volume), [120, 900, 3600].contains(limit),
      ["codex", "melo"].contains(voice)
    else { throw ProfileError.invalid }
  }

  func encoded() throws -> Data {
    try validate()
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
    return try encoder.encode(self)
  }

  static func decode(_ data: Data) throws -> Self {
    guard data.count <= 4096,
      let object = try JSONSerialization.jsonObject(with: data) as? [String: Any],
      Set(object.keys)
        == Set([
          "format", "wake", "mode", "window", "volume", "cue", "limit", "voice", "duplex",
        ])
    else { throw ProfileError.invalid }
    let profile = try JSONDecoder().decode(Self.self, from: data)
    try profile.validate()
    return profile
  }

  static func read(_ url: URL) throws -> Self {
    let info = try url.resourceValues(forKeys: [
      .isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey,
    ])
    guard info.isRegularFile == true, info.isSymbolicLink != true, (info.fileSize ?? 4097) <= 4096
    else { throw ProfileError.invalid }
    let file = try FileHandle(forReadingFrom: url)
    defer { try? file.close() }
    return try decode(file.read(upToCount: 4097) ?? Data())
  }
}
