#if HOME
  import AppKit
  import Foundation
  import ServiceManagement
  import SwiftUI

  private let jade = Color(red: 0.02, green: 0.46, blue: 0.43)
  private let dailyTitle = "OpenSpeaker · 家庭版"

  @MainActor
  struct HouseholdPanel: View {
    @ObservedObject var studio: Studio
    let preview: Bool
    @AppStorage("wake-v2") private var name = "小白小白、你好小白"
    @AppStorage("mode-v1") private var mode = "chat"
    @AppStorage("window-v1") private var seconds = 45
    @AppStorage("home.preconnect") private var leadTime = 180
    @AppStorage("home.replyGain") private var replyGain = 8.0
    @AppStorage("cue-v1") private var cue = true
    @AppStorage("task-controls-v2") private var tasks = true
    @AppStorage("read-progress-v2") private var details = true
    @AppStorage("voice-engine-v3") private var voice = "codex"
    @AppStorage("paused.home") private var paused = false
    @State private var draft = ""
    @State private var refreshing: Task<Void, Never>?
    @State private var login = SMAppService.mainApp.status == .enabled
    @State private var initial = true

    var firstName: String {
      String(name.split(whereSeparator: { "、，,/;；".contains($0) }).first ?? "小白小白")
    }
    var external: Bool { studio.connections.kind != "codex" }
    var configured: Bool {
      preview
        || FileManager.default.fileExists(
          atPath: FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(
            "Library/Application Support/OpenSpeaker/Home/host.pem"
          ).path)
    }
    var title: String {
      if !configured { return "等待首次安装" }
      if paused { return "已暂停" }
      if studio.stopping { return "正在应用设置" }
      if !studio.busy { return "等待服务就绪" }
      if studio.homeState == "muted" { return "音箱已禁麦" }
      if studio.homeState == "native" || studio.stockBusy { return "小爱正在接管" }
      if studio.listening {
        if studio.phase == "connecting" { return "正在连接 " + studio.connections.label }
        if studio.phase == "speaking" { return "正在回答" }
        return studio.phase == "listening" ? "请说话" : "正在处理"
      }
      switch studio.homeState {
      case "loading": return "准备语音服务"
      case "standby": return "等待唤醒"
      case "conversation": return "已唤醒"
      case "quiet", "connected": return "等待小爱空闲"
      case "muted": return "音箱已禁麦"
      case "offline": return "等待家庭网络"
      case "level": return "请检查音箱音量"
      case "recovering": return "正在恢复待机"
      default: return "正在寻找音箱"
      }
    }
    var subtitle: String {
      if !configured { return "尚未登记家庭版音箱，不会打开麦克风。" }
      if paused { return "已停止自定义唤醒，原生小爱仍可用。" }
      if studio.homeState == "muted" { return "自定义语音已停止，解除后回到本地待唤醒。" }
      if studio.listening && studio.seconds > 0 { return "还可直接追问 \(studio.seconds) 秒，说「你挂断」即可结束。" }
      if studio.homeState == "standby" {
        if !external && voice == "codex" && studio.preconnect == "ready" {
          return "GPT-Live 已预连接，直接说「\(firstName)」就能开始。"
        }
        return external
          ? "说「\(firstName)」，就能与 \(studio.connections.label) 对话。" : "说「\(firstName)，现在有哪些任务在跑？」"
      }
      if studio.homeState == "conversation" { return "说「你挂断」或「结束对话」回到待机。" }
      if studio.homeState == "native" || studio.stockBusy { return "等小爱说完，音箱会自动回到待唤醒状态。" }
      return "同一家庭网络内自动连接，断线后会自行重试。"
    }
    var statusSymbol: String {
      if studio.homeState == "muted" || paused { return "mic.slash.fill" }
      if studio.listening { return "waveform" }
      if studio.homeState == "standby" { return "hifispeaker.2.fill" }
      return "wifi"
    }
    var profile: [String: Any] {
      [
        "transport": "home", "name": name, "mode": mode, "seconds": seconds, "cue": cue,
        "voice": external ? "melo" : voice, "tasks": !external && tasks, "details": details,
        "duplex": true, "replyGain": Int(replyGain),
        "preconnect": external || voice != "codex" ? 0 : leadTime,
        "desktopThread": studio.connections.linkedDesktop ?? "",
      ]
    }
    func resume() {
      guard !preview, configured, !paused, !studio.settings else { return }
      studio.runAtHome(profile)
    }
    func changed() {
      guard !initial, !preview else { return }
      refreshing?.cancel()
      refreshing = Task { @MainActor in
        try? await Task.sleep(nanoseconds: 350_000_000)
        guard !Task.isCancelled else { return }
        resume()
      }
    }
    func saveName() {
      let value = draft.trimmingCharacters(in: .whitespacesAndNewlines)
      let profile = VoiceProfile(
        wake: value, mode: mode, window: seconds, volume: 0.33, cue: cue, limit: 900, voice: voice,
        duplex: true)
      guard (try? profile.encoded()) != nil else {
        studio.message = "请输入 1 至 4 个称呼，不要使用原生小爱或结束口令。"
        return
      }
      name = value
      draft = value
      changed()
    }
    @ViewBuilder var history: some View {
      HStack {
        Text("最近对话").font(.headline)
        Spacer()
        if !studio.history.isEmpty {
          Button("清空显示") { studio.history = [] }.buttonStyle(.plain).foregroundStyle(.secondary)
        }
        Button("清除对话记忆") { studio.clearDialogue() }
          .buttonStyle(.plain).foregroundStyle(jade)
          .help("结束当前对话并清除本机保留的上文和显示，不影响任务与编号。")
      }
      ScrollViewReader { proxy in
        ScrollView {
          VStack(alignment: .leading, spacing: 12) {
            if studio.history.isEmpty {
              Label("待机时只在音箱本地识别称呼。", systemImage: "ear")
              Label("随时喊「小爱同学」，原生助手优先。", systemImage: "waveform.badge.mic")
              Label("说「你挂断」结束，1 小时内再喊名字可接着聊。", systemImage: "bubble.left.and.bubble.right")
            } else {
              ForEach(studio.history) { item in
                HStack(alignment: .top, spacing: 12) {
                  Text(item.who).font(.callout.weight(.semibold)).foregroundStyle(
                    item.who == "你" ? jade : Color.blue
                  ).frame(width: 77, alignment: .leading)
                  Text(item.text).textSelection(.enabled).fixedSize(
                    horizontal: false, vertical: true)
                }.id(item.id)
              }
            }
          }.foregroundStyle(studio.history.isEmpty ? Color.secondary : Color.primary)
            .frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 4)
        }.onChange(of: studio.history.last?.id) { _, id in
          if let id { proxy.scrollTo(id, anchor: .bottom) }
        }
      }.frame(minHeight: 90)
    }
    var body: some View {
      VStack(alignment: .leading, spacing: 15) {
        HStack(spacing: 11) {
          Image(systemName: "hifispeaker.fill").font(.system(size: 22)).foregroundStyle(.white)
            .frame(width: 40, height: 40).background(
              jade.gradient, in: RoundedRectangle(cornerRadius: 12))
          VStack(alignment: .leading, spacing: 2) {
            Text("OpenSpeaker").font(.title3.bold())
            Text("家庭音箱  ·  Wi-Fi").font(.caption).foregroundStyle(.secondary)
          }
          Spacer()
          Toggle(
            "登录时启动",
            isOn: Binding(
              get: { login },
              set: { on in
                guard !preview else { return }
                do {
                  if on {
                    try SMAppService.mainApp.register()
                  } else {
                    try SMAppService.mainApp.unregister()
                  }
                  login = SMAppService.mainApp.status == .enabled
                  if login != on { studio.message = "请在系统设置的登录项中确认 OpenSpeaker 家庭版。" }
                } catch { studio.message = "可在系统设置的登录项中管理家庭版。" }
              })
          ).toggleStyle(.switch).controlSize(.small)
        }
        VStack(spacing: 9) {
          ZStack {
            Circle().fill(jade.opacity(.init(0.08))).frame(width: 75, height: 75)
            Circle().stroke(jade.opacity(0.20), lineWidth: 1).frame(width: 62, height: 62)
            Image(systemName: statusSymbol).font(.system(size: 28, weight: .medium))
              .foregroundStyle(jade)
          }
          Text(title).font(.system(size: 23, weight: .semibold))
          Text(subtitle).font(.callout).multilineTextAlignment(.center).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
          HStack(spacing: 12) {
            if studio.listening { Button("结束对话") { studio.endTurn() } }
            if configured {
              Button(action: {
                paused.toggle()
                if paused { studio.pauseHome() } else { resume() }
              }) {
                Label(
                  paused ? "恢复语音唤醒" : "暂停语音唤醒", systemImage: paused ? "play.fill" : "pause.fill")
              }.buttonStyle(.bordered).disabled(studio.stopping)
            }
          }.padding(.top, 3)
        }.frame(maxWidth: .infinity).padding(.vertical, 16).background(
          jade.opacity(0.065), in: RoundedRectangle(cornerRadius: 18))
        if !studio.message.isEmpty {
          Label(studio.message, systemImage: "exclamationmark.circle").foregroundStyle(.orange)
            .font(.callout).fixedSize(horizontal: false, vertical: true)
        }
        VStack(spacing: 12) {
          Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 12) {
            GridRow {
              Text("唤醒词")
              TextField("小白小白、你好小白", text: $draft).textFieldStyle(.roundedBorder).onSubmit(saveName)
              Button("应用", action: saveName).disabled(name == draft || preview)
            }
            GridRow {
              Text("对话助手")
              Text(studio.connections.label).fontWeight(.medium)
              Button("更改") { studio.settings = true }.disabled(
                studio.proposal != nil || studio.updating)
            }
            GridRow {
              Text("回答声音")
              if external {
                Text("本机识别与朗读 · \(studio.connections.label)").foregroundStyle(.secondary)
                  .gridCellColumns(2)
              } else {
                Picker("", selection: $voice) {
                  Text("Codex · GPT-Live").tag("codex")
                  Text("本机快答 · MeloTTS").tag("melo")
                }
                .pickerStyle(.segmented).labelsHidden().gridCellColumns(2)
              }
            }
            if !external && voice == "codex" {
              GridRow {
                Text("预连接")
                Picker("预连接", selection: $leadTime) {
                  Text("关闭").tag(0)
                  Text("20 秒").tag(20)
                  Text("3 分钟").tag(180)
                }.labelsHidden().pickerStyle(.segmented)
                Text(
                  studio.preconnect == "ready"
                    ? "已就绪" : studio.preconnect == "connecting" ? "准备中" : "按需连接"
                )
                .font(.caption)
                .foregroundStyle(studio.preconnect == "ready" ? jade : Color.secondary)
              }
            }
            GridRow {
              Text("对话方式")
              Picker("", selection: $mode) {
                Text("连续").tag("chat")
                Text("每句唤醒").tag("each")
                Text("自动").tag("auto")
              }.labelsHidden().pickerStyle(.segmented)
              Picker("追问时间", selection: $seconds) {
                ForEach([30, 45, 60], id: \.self) { v in Text("\(v) 秒").tag(v) }
              }.labelsHidden().fixedSize().disabled(mode == "each")
            }
          }
          HStack {
            Toggle("唤醒提示音", isOn: $cue)
            Spacer()
            if !external {
              Toggle("管理任务", isOn: $tasks)
              Spacer()
              Toggle("播报摘要", isOn: $details).disabled(!tasks)
            }
          }.controlSize(.small)
          Text(
            external
              ? "唤醒后由本机转写，文字交给选中的 Agent。"
              : voice == "codex"
                ? (leadTime == 0 ? "唤醒后才连接 GPT-Live，使用当前订阅额度。" : "预连接可能占用订阅额度。3 分钟模式仅发数字静音，唤醒前不传房间声音。")
                : "报时、日期、简单算术和已有结果由本机快答，其他问题交给 Codex。"
          )
          .font(.caption).foregroundStyle(.secondary).frame(
            maxWidth: .infinity, alignment: .leading)
        }.disabled(studio.listening || studio.stopping || studio.settings)
        HStack(spacing: 10) {
          Label("回答音量", systemImage: "speaker.wave.2")
          Slider(value: $replyGain, in: 0...12, step: 1)
            .accessibilityLabel("自定义助手回答增益")
          Text("+\(Int(replyGain)) dB").monospacedDigit().frame(width: 56, alignment: .trailing)
        }
        .help("只调节自定义助手回答的响度。0 dB 为原始响度，默认 +8 dB。小爱同学和唤醒提示音不变。")
        Divider()
        history
        Label("关掉窗口后仍在菜单栏运行，退出应用会停止服务。", systemImage: "menubar.rectangle").font(.caption)
          .foregroundStyle(.secondary)
      }.padding(23).frame(
        minWidth: 500, idealWidth: 545, maxWidth: 760, minHeight: 675, idealHeight: 738
      )
      .tint(jade)
      .onAppear {
        draft = name
        if initial {
          initial = false
          resume()
        }
      }
      .onChange(of: replyGain) { _, v in
        if !preview { studio.setReplyGain(Int(v)) }
      }
      .onChange(of: leadTime) { _, _ in changed() }
      .onChange(of: mode) { _, _ in changed() }
      .onChange(of: seconds) { _, _ in changed() }
      .onChange(of: tasks) { _, _ in changed() }
      .onChange(of: details) { _, _ in changed() }
      .onChange(of: cue) { _, _ in changed() }
      .onChange(of: voice) { _, _ in changed() }
      .onChange(of: studio.connections) { _, _ in changed() }
    }
  }

  @MainActor final class HomeDelegate: NSObject, NSApplicationDelegate {
    let studio = Studio()
    var window: NSWindow!
    var item: NSStatusItem!
    func applicationDidFinishLaunching(_ n: Notification) {
      let a = CommandLine.arguments
      let preview = a.count == 3 && a[1] == "--render-home"
      if !preview, studio.connections.desktopThread == nil,
        let arg = a.first(where: { $0.hasPrefix("--bind-desktop=") }),
        let id = UUID(uuidString: String(arg.dropFirst("--bind-desktop=".count)))
      {
        studio.connections.desktopThread = id.uuidString.lowercased()
        studio.connections.desktopEnabled = true
        studio.connections.store()
      }
      if !preview && a.contains("--enable-at-login")
        && SMAppService.mainApp.status == .notRegistered
      {
        do { try SMAppService.mainApp.register() } catch {
          studio.message = "登录启动未开启，可在系统设置的登录项中确认。"
        }
      }
      if preview {
        studio.connections.desktopEnabled = true
        studio.connections.desktopThread = UUID().uuidString
        studio.busy = true
        studio.homeState = "standby"
        studio.phase = "standby"
      }
      let content = HStack(spacing: 0) {
        HouseholdPanel(studio: studio, preview: preview)
        Divider()
        TaskPanel(studio: studio)
      }
      if preview {
        let view = NSHostingView(
          rootView: content.frame(width: 994, height: 750).background(Color.white).environment(
            \.colorScheme, .light))
        let canvas = NSWindow(
          contentRect: NSRect(x: 0, y: 0, width: 994, height: 750), styleMask: [.borderless],
          backing: .buffered, defer: false)
        canvas.appearance = NSAppearance(named: .aqua)
        canvas.contentView = view
        self.window = canvas
        canvas.setFrameOrigin(NSPoint(x: -12000, y: -12000))
        canvas.orderBack(nil)
        canvas.contentView?.layoutSubtreeIfNeeded()
        canvas.displayIfNeeded()
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) {
          let r = view.bounds
          view.layoutSubtreeIfNeeded()
          guard let image = view.bitmapImageRepForCachingDisplay(in: r) else { exit(1) }
          view.cacheDisplay(in: r, to: image)
          guard let data = image.representation(using: .png, properties: [:]) else { exit(1) }
          do { try data.write(to: URL(fileURLWithPath: a[2]), options: .withoutOverwriting) } catch
          { exit(2) }
          exit(0)
        }
        return
      }
      let w = NSWindow(contentViewController: NSHostingController(rootView: content))
      window = w
      w.title = dailyTitle
      w.isReleasedWhenClosed = false
      w.styleMask = [.closable, .titled, .resizable, .miniaturizable]
      w.contentMinSize = NSSize(width: 920, height: 700)
      w.setContentSize(NSSize(width: 986, height: 750))
      w.center()
      let menu = NSMenu()
      let root = NSMenuItem()
      menu.addItem(root)
      root.submenu = NSMenu()
      root.submenu?.addItem(withTitle: "显示家庭音箱", action: #selector(openPanel), keyEquivalent: "0")
        .target = self
      root.submenu?.addItem(
        withTitle: "退出家庭版", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
      let edit = NSMenuItem()
      menu.addItem(edit)
      edit.submenu = NSMenu(title: "编辑")
      for (label, key, selector) in [
        ("剪切", "x", "cut:"), ("复制", "c", "copy:"), ("粘贴", "v", "paste:"), ("全选", "a", "selectAll:"),
      ] {
        edit.submenu?.addItem(withTitle: label, action: Selector(selector), keyEquivalent: key)
      }
      NSApp.mainMenu = menu
      item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
      item.button?.image = NSImage(
        systemSymbolName: "hifispeaker.2", accessibilityDescription: "OpenSpeaker")
      item.button?.toolTip = dailyTitle
      item.button?.target = self
      item.button?.action = #selector(openPanel)
      openPanel()
    }
    @objc func openPanel() {
      window.makeKeyAndOrderFront(nil)
      NSApp.activate(ignoringOtherApps: true)
    }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool)
      -> Bool
    {
      openPanel()
      return true
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func applicationWillTerminate(_ n: Notification) { studio.shutdown() }
  }
  @main struct HomeMain {
    @MainActor static func main() {
      signal(SIGPIPE, SIG_IGN)
      let app = NSApplication.shared
      let d = HomeDelegate()
      app.setActivationPolicy(
        CommandLine.arguments.contains("--render-home") ? .prohibited : .regular)
      app.delegate = d
      withExtendedLifetime(d) { app.run() }
    }
  }
#endif
