import Foundation

// No application, microphone or defaults required.
@main
struct VoiceProfileCheck {
  static func main() throws {
    let settings = VoiceProfile(
      wake: "小白小白、你好小白", mode: "chat", window: 45, volume: 0.33,
      cue: true, limit: 120, voice: "codex", duplex: true)
    let encoded = try settings.encoded()
    let result = try VoiceProfile.decode(encoded)
    precondition(settings == result)
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
    defer { try? FileManager.default.removeItem(at: directory) }
    let file = directory.appendingPathComponent("OpenSpeaker.json")
    try encoded.write(to: file, options: .atomic)
    let imported = try VoiceProfile.read(file)
    precondition(imported == settings)
    let alias = directory.appendingPathComponent("other.json")
    try FileManager.default.createSymbolicLink(at: alias, withDestinationURL: file)
    precondition((try? VoiceProfile.read(alias)) == nil)
    precondition((try? VoiceProfile.read(directory)) == nil)
    let values = try JSONSerialization.jsonObject(with: encoded) as! [String: Any]
    precondition(
      Set(values.keys)
        == Set([
          "format", "wake", "mode", "window", "volume", "cue", "limit", "voice", "duplex",
        ]))
    for (name, value) in [
      ("wake", "小爱同学" as Any), ("wake", "小白小白、结束对话"), ("window", 5),
      ("limit", 7_200), ("voice", "system"), ("mode", "remote"), ("volume", 0.91),
      ("mode", 3), ("format", "newer"), ("wake", "晨光、海浪、星空、草地、白云"),
      ("wake", "小白\n小白"), ("wake", "remote.example.org"),
      ("agent", ["path": "/usr/bin/false"]), ("enableTasks", true),
      ("shortcut", "Example"), ("account", "example"), ("start", true),
    ] {
      var invalid = values
      invalid[name] = value
      let data = try JSONSerialization.data(withJSONObject: invalid)
      precondition((try? VoiceProfile.decode(data)) == nil, "unexpected value for \(name)")
    }
    precondition((try? VoiceProfile.decode(encoded + Data(repeating: 32, count: 5_000))) == nil)
    var alternate = values
    alternate["mode"] = "each"
    alternate["voice"] = "melo"
    alternate["wake"] = "hello bridge,小白小白"
    let other = try VoiceProfile.decode(JSONSerialization.data(withJSONObject: alternate))
    precondition(other.mode == "each" && other.voice == "melo" && other.wake.hasPrefix("hello"))
    print("Voice profile round trip, field allowlist and validation passed.")
  }
}
