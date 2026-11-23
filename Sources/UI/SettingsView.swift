import SwiftUI
import AppKit

struct SettingsView: View {
    @ObservedObject var app: AppState

    var body: some View {
        TabView {
            GeneralTab(app: app)
                .tabItem { Label("Général", systemImage: "gearshape") }
            AlertsTab(app: app)
                .tabItem { Label("Alertes", systemImage: "bell.badge") }
            FoldersTab(app: app)
                .tabItem { Label("Dossiers", systemImage: "folder") }
            CleanupTab(app: app)
                .tabItem { Label("Nettoyage", systemImage: "sparkles") }
            AboutTab(app: app)
                .tabItem { Label("À propos", systemImage: "info.circle") }
        }
        .frame(width: 520, height: 680)
    }
}

// MARK: - Général

private struct GeneralTab: View {
    @ObservedObject var app: AppState
    @State private var launchAtLogin = LoginItem.isEnabled

    var body: some View {
        Form {
            Section {
                Picker("Affichage dans la barre", selection: $app.config.menuBarStyle) {
                    ForEach(MenuBarStyle.allCases) { Text($0.label).tag($0) }
                }
                Text(app.config.menuBarStyle.hint)
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
            } header: {
                Text("Apparence")
            } footer: {
                Text("Une barre de menus saturée n'affiche pas un élément trop large : macOS lui attribue une position mais ne le dessine pas. Si l'icône disparaît, reviens à la jauge ou à l'icône seule, les deux formats les plus étroits.")
                    .font(.system(size: 10))
                    .foregroundStyle(.tertiary)
            }

            Section("Fréquences") {
                Picker("Relevé de l'espace libre", selection: $app.config.sampleIntervalMinutes) {
                    ForEach([1, 2, 5, 10, 15, 30], id: \.self) { Text("\($0) min").tag($0) }
                }
                Picker("Mesure des dossiers", selection: $app.config.scanIntervalHours) {
                    ForEach([1, 3, 6, 12, 24], id: \.self) { Text("\($0) h").tag($0) }
                }
                Picker("Conservation de l'historique", selection: $app.config.historyRetentionDays) {
                    ForEach([7, 30, 60, 180, 365], id: \.self) { Text("\($0) jours").tag($0) }
                }
            }

            Section("Démarrage") {
                Toggle("Lancer à l'ouverture de session", isOn: $launchAtLogin)
                    .onChange(of: launchAtLogin) { _, newValue in
                        LoginItem.set(newValue)
                        launchAtLogin = LoginItem.isEnabled
                    }
            }
        }
        .formStyle(.grouped)
    }
}

// MARK: - Alertes

private struct AlertsTab: View {
    @ObservedObject var app: AppState

    var body: some View {
        Form {
            Section {
                Toggle("Envoyer des notifications", isOn: $app.config.notificationsEnabled)
            } footer: {
                Text("Sans certificat Developer ID, macOS refuse l'API native et les bannières s'affichent sous l'identité de l'Éditeur de script. Le texte reste celui de DiskWatch.")
                    .font(.system(size: 10))
                    .foregroundStyle(.tertiary)
            }

            Section {
                ThresholdEditor(values: $app.config.lowSpaceThresholdsGo)
            } header: {
                Text("Seuils d'espace faible")
            } footer: {
                Text("Une alerte par seuil franchi vers le bas. Elle se réarme si l'espace remonte de 8 % au-dessus du seuil.")
                    .font(.system(size: 10))
                    .foregroundStyle(.tertiary)
            }

            Section("Détection de dérive") {
                SliderRow(title: "Chute rapide", value: $app.config.spikeGoPerHour,
                          range: 1...20, step: 0.5, unit: "Go en 1 h")
                SliderRow(title: "Baisse continue", value: $app.config.dailyDropGo,
                          range: 5...100, step: 5, unit: "Go sur 24 h")
                SliderRow(title: "Croissance d'un dossier", value: $app.config.folderGrowthGo,
                          range: 1...20, step: 0.5, unit: "Go entre deux mesures")
            }
        }
        .formStyle(.grouped)
    }
}

private struct SliderRow: View {
    let title: String
    @Binding var value: Double
    let range: ClosedRange<Double>
    let step: Double
    let unit: String

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack {
                Text(title)
                Spacer()
                Text("\(value, format: .number.precision(.fractionLength(value == value.rounded() ? 0 : 1))) \(unit)")
                    .font(.system(size: 11, design: .rounded))
                    .monospacedDigit()
                    .foregroundStyle(.secondary)
            }
            Slider(value: $value, in: range, step: step)
        }
    }
}

private struct ThresholdEditor: View {
    @Binding var values: [Double]

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(Array(values.sorted(by: >).enumerated()), id: \.offset) { index, v in
                HStack {
                    Image(systemName: index == 0 ? "exclamationmark.circle" : "exclamationmark.triangle.fill")
                        .foregroundStyle(index == 0 ? Color.orange : Color.red)
                        .font(.system(size: 11))
                    Text(index == 0 ? "Avertissement" : "Niveau \(index + 1)")
                        .font(.system(size: 11))
                    Spacer()
                    Stepper(value: binding(for: index), in: 1...500, step: 5) {
                        Text("\(Int(values.sorted(by: >)[index])) Go")
                            .font(.system(size: 11, design: .rounded))
                            .monospacedDigit()
                            .frame(width: 56, alignment: .trailing)
                    }
                    Button {
                        var s = values.sorted(by: >)
                        s.remove(at: index)
                        values = s
                    } label: {
                        Image(systemName: "minus.circle")
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(.secondary)
                    .disabled(values.count <= 1)
                }
            }

            Button {
                let smallest = values.min() ?? 10
                values = (values + [max(1, smallest / 2)]).sorted(by: >)
            } label: {
                Label("Ajouter un seuil", systemImage: "plus.circle")
                    .font(.system(size: 11))
            }
            .buttonStyle(.plain)
            .foregroundStyle(Color.accentColor)
            .disabled(values.count >= 6)
        }
    }

    private func binding(for index: Int) -> Binding<Double> {
        Binding(
            get: { values.sorted(by: >)[index] },
            set: { newValue in
                var s = values.sorted(by: >)
                s[index] = newValue
                values = s.sorted(by: >)
            })
    }
}

// MARK: - Dossiers

private struct FoldersTab: View {
    @ObservedObject var app: AppState
    @State private var selection: String?

    var body: some View {
        VStack(spacing: 0) {
            List(selection: $selection) {
                ForEach(app.config.watchedPaths, id: \.self) { path in
                    HStack(spacing: 8) {
                        Image(systemName: FileManager.default.fileExists(atPath: Paths.expand(path))
                              ? "folder.fill" : "folder.badge.questionmark")
                            .foregroundStyle(FileManager.default.fileExists(atPath: Paths.expand(path))
                                             ? Color.accentColor : Color.secondary)
                        Text(path)
                            .font(.system(size: 11))
                            .lineLimit(1)
                            .truncationMode(.middle)
                        Spacer()
                        if let row = app.rows.first(where: { $0.path == path }) {
                            Text(Fmt.size(row.size))
                                .font(.system(size: 10, design: .rounded))
                                .monospacedDigit()
                                .foregroundStyle(.secondary)
                        }
                    }
                    .tag(path)
                }
            }
            .listStyle(.inset(alternatesRowBackgrounds: true))

            HStack(spacing: 8) {
                Button { addFolder() } label: { Image(systemName: "plus") }
                Button {
                    if let s = selection {
                        app.config.watchedPaths.removeAll { $0 == s }
                        selection = nil
                    }
                } label: { Image(systemName: "minus") }
                .disabled(selection == nil)

                Spacer()

                Button("Rétablir la sélection par défaut") {
                    app.config.watchedPaths = Config.defaultPaths
                }
                .font(.system(size: 11))
            }
            .buttonStyle(.borderless)
            .padding(10)
        }
        .overlay(alignment: .bottom) {
            Text("Évite d'imbriquer un dossier dans un autre déjà surveillé : les tailles seraient comptées deux fois.")
                .font(.system(size: 10))
                .foregroundStyle(.tertiary)
                .padding(.horizontal, 12)
                .padding(.bottom, 2)
                .opacity(0)
        }
    }

    private func addFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = true
        panel.prompt = "Surveiller"
        panel.message = "Choisis les dossiers à surveiller"
        panel.directoryURL = FileManager.default.homeDirectoryForCurrentUser
        guard panel.runModal() == .OK else { return }
        let added = panel.urls.map { Paths.abbreviate($0.path) }
        app.config.watchedPaths = Array(Set(app.config.watchedPaths + added)).sorted()
    }
}

// MARK: - Nettoyage

private struct CleanupTab: View {
    @ObservedObject var app: AppState
    // Les listes s'éditent comme du texte : se lier directement au tableau ferait
    // disparaître le retour à la ligne à peine tapé, la ligne vide étant écartée.
    @State private var cachesText: String
    @State private var patternsText: String
    @State private var reposText: String

    init(app: AppState) {
        _app = ObservedObject(wrappedValue: app)
        _cachesText = State(initialValue: app.config.cleanupCachePaths.joined(separator: "\n"))
        _patternsText = State(initialValue: app.config.cleanupTempPatterns.joined(separator: "\n"))
        _reposText = State(initialValue: app.config.playwrightRunsRepos.joined(separator: "\n"))
    }

    var body: some View {
        Form {
            automaticSection
            rulesSection
            cachesSection
            patternsSection
            nodeModulesSection
            playwrightRunsSection
            previewSection
        }
        .formStyle(.grouped)
    }

    // MARK: Automatique

    private var automaticSection: some View {
        Section {
            Toggle("Nettoyage automatique", isOn: $app.config.cleanupEnabled)
            Picker("Fréquence", selection: $app.config.cleanupIntervalHours) {
                ForEach([6, 12, 24], id: \.self) { Text("Toutes les \($0) h").tag($0) }
            }
            .disabled(!app.config.cleanupEnabled)
            Picker("Âge minimal", selection: $app.config.cleanupMinAgeHours) {
                ForEach([12, 24, 48, 168], id: \.self) { Text($0 == 168 ? "7 jours" : "\($0) h").tag($0) }
            }
            Toggle("Nettoyer dès qu'un seuil d'espace faible est franchi", isOn: $app.config.cleanOnLowSpace)
                .disabled(!app.config.cleanupEnabled)
        } header: {
            Text("Automatique")
        } footer: {
            Text("Rien n'est supprimé tant qu'un processus l'ouvre ou qu'il a changé depuis moins que l'âge minimal. En cas d'urgence, les caches de compilation se contentent de 3 h. Le même âge vaut pour « Nettoyer maintenant ».")
                .font(.system(size: 10))
                .foregroundStyle(.tertiary)
        }
    }

    // MARK: Règles

    private var rulesSection: some View {
        Section("Règles") {
            ForEach(CleanupRule.allCases) { rule in
                VStack(alignment: .leading, spacing: 3) {
                    Toggle(rule.label, isOn: ruleBinding(rule))
                    Text(rule.summary)
                        .font(.system(size: 10))
                        .foregroundStyle(.tertiary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private func ruleBinding(_ rule: CleanupRule) -> Binding<Bool> {
        Binding(get: { app.config.isEnabled(rule) },
                set: { app.config.cleanupRules[rule.rawValue] = $0 })
    }

    // MARK: Listes

    private var cachesSection: some View {
        Section {
            listEditor(text: $cachesText,
                       current: app.config.cleanupCachePaths,
                       defaults: Config.defaultCachePaths) { app.config.cleanupCachePaths = $0 }
        } header: {
            Text("Caches de compilation")
        } footer: {
            Text("Un dossier par ligne, « ~ » accepté. Seuls les fichiers sont supprimés, jamais le dossier lui-même. Un dossier hors de ton dossier personnel, ou trop large, est refusé.")
                .font(.system(size: 10))
                .foregroundStyle(.tertiary)
        }
        .disabled(!app.config.isEnabled(.caches))
    }

    private var patternsSection: some View {
        Section {
            listEditor(text: $patternsText,
                       current: app.config.cleanupTempPatterns,
                       defaults: Config.defaultTempPatterns) { app.config.cleanupTempPatterns = $0 }
        } header: {
            Text("Restes temporaires")
        } footer: {
            Text("Un motif par ligne (« * » et « ? » acceptés), comparé aux noms de /private/tmp et du dossier temporaire. Un motif de moins de trois caractères fixes est ignoré : il viserait trop large.")
                .font(.system(size: 10))
                .foregroundStyle(.tertiary)
        }
        .disabled(!app.config.isEnabled(.temp))
    }

    /// Une entrée par ligne, ligne vide et espaces de bord écartés.
    private static func lines(_ text: String) -> [String] {
        text.split(separator: "\n").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }

    @ViewBuilder
    private func listEditor(text: Binding<String>, current: [String], defaults: [String],
                            commit: @escaping ([String]) -> Void) -> some View {
        TextEditor(text: text)
            .font(.system(size: 11, design: .monospaced))
            .scrollContentBackground(.hidden)
            .padding(4)
            .frame(height: 96)
            .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 5))
            .onChange(of: text.wrappedValue) { _, new in commit(Self.lines(new)) }
            // Réglages rétablis ailleurs : le texte suit.
            .onChange(of: current) { _, new in
                if Self.lines(text.wrappedValue) != new { text.wrappedValue = new.joined(separator: "\n") }
            }
        HStack {
            Spacer()
            Button("Rétablir la liste par défaut") { commit(defaults) }
                .buttonStyle(.borderless)
                .font(.system(size: 11))
                .disabled(current == defaults)
        }
    }

    // MARK: node_modules

    private var nodeModulesSection: some View {
        Section {
            ForEach(app.config.nodeModulesRoots, id: \.self) { root in
                HStack(spacing: 8) {
                    Image(systemName: "folder")
                        .font(.system(size: 11))
                        .foregroundStyle(.secondary)
                    Text(root)
                        .font(.system(size: 11))
                        .lineLimit(1)
                        .truncationMode(.middle)
                    Spacer()
                    Button {
                        app.config.nodeModulesRoots.removeAll { $0 == root }
                    } label: {
                        Image(systemName: "minus.circle")
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(.secondary)
                }
            }
            Button { addRoot() } label: {
                Label("Ajouter un dossier…", systemImage: "plus.circle")
                    .font(.system(size: 11))
            }
            .buttonStyle(.plain)
            .foregroundStyle(Color.accentColor)

            Picker("Sans modification depuis", selection: $app.config.nodeModulesIdleDays) {
                ForEach([14, 30, 60, 90], id: \.self) { Text("\($0) jours").tag($0) }
            }
        } header: {
            Text("node_modules des projets inactifs")
        } footer: {
            Text("Cherche jusqu'à cinq niveaux de profondeur, sans entrer dans les dossiers cachés. Un node_modules n'est supprimé que si son projet contient un package.json et qu'aucun de ses fichiers n'a changé depuis le délai choisi.")
                .font(.system(size: 10))
                .foregroundStyle(.tertiary)
        }
        .disabled(!app.config.isEnabled(.nodeModules))
    }

    private func addRoot() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = true
        panel.prompt = "Chercher ici"
        panel.message = "Choisis les dossiers où chercher des node_modules"
        panel.directoryURL = FileManager.default.homeDirectoryForCurrentUser
        guard panel.runModal() == .OK else { return }
        let added = panel.urls.map { Paths.abbreviate($0.path) }
        app.config.nodeModulesRoots = Array(Set(app.config.nodeModulesRoots + added)).sorted()
    }

    // MARK: Runs Playwright

    private var playwrightRunsSection: some View {
        Section {
            listEditor(text: $reposText,
                       current: app.config.playwrightRunsRepos,
                       defaults: Config.defaultPlaywrightRunsRepos) { app.config.playwrightRunsRepos = $0 }
            Picker("Garder les runs pendant", selection: $app.config.playwrightRunsMaxAgeDays) {
                ForEach([3, 7, 14, 30], id: \.self) { Text("\($0) jours").tag($0) }
            }
        } header: {
            Text("Runs Playwright anciens")
        } footer: {
            Text("Un dépôt Git par ligne, « ~ » accepté ; liste vide, la règle ne fait rien. Tous ses worktrees sont parcourus, mais seuls les dossiers e2e/test-results/runs/eventflow-playwright-* sont visés, et seulement si Git les ignore. Le délai se compte depuis le dernier fichier modifié du run ; en urgence, il descend à 3 jours.")
                .font(.system(size: 10))
                .foregroundStyle(.tertiary)
        }
        .disabled(!app.config.isEnabled(.playwrightRuns))
    }

    // MARK: Aperçu

    private var previewSection: some View {
        Section {
            HStack(spacing: 10) {
                Button("Aperçu") { app.previewCleanup() }
                    .disabled(app.isCleaning)
                Button("Nettoyer maintenant") { app.clean() }
                    .disabled(app.isCleaning)
                Spacer()
                if app.isCleaning {
                    ProgressView(value: app.cleanupProgress)
                        .progressViewStyle(.linear)
                        .frame(width: 70)
                    Button(app.cleanupStopping ? "Arrêt…" : "Arrêter") { app.cancelCleanup() }
                        .buttonStyle(.plain)
                        .font(.system(size: 11))
                        .foregroundStyle(.secondary)
                        .disabled(app.cleanupStopping)
                }
            }
            if let last = app.lastCleanup {
                Text("Dernier passage \(Fmt.age(last.date)) : \(last.freedText)")
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
            }
            if let preview = app.cleanupPreview {
                CleanupPreviewView(report: preview)
            }
        } header: {
            Text("Aperçu")
        } footer: {
            Text("L'aperçu fait le même parcours qu'un vrai passage, avec les mêmes garde-fous, mais ne supprime rien.")
                .font(.system(size: 10))
                .foregroundStyle(.tertiary)
        }
    }
}

private struct CleanupPreviewView: View {
    let report: CleanupReport

    private static let shown = 40

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Aperçu calculé \(Fmt.age(report.date))")
                .font(.system(size: 10))
                .foregroundStyle(.tertiary)

            if report.status == .aborted {
                Text(report.errors.first ?? "Aperçu impossible.")
                    .font(.system(size: 11))
                    .foregroundStyle(.orange)
            } else {
                totals
                if !report.items.isEmpty {
                    Divider()
                    biggest
                }
                keptNote
            }
            errorsNote
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var totals: some View {
        VStack(spacing: 3) {
            ForEach(CleanupRule.allCases) { rule in
                if report.items.contains(where: { $0.rule == rule }) {
                    line(rule.label, Fmt.bytes(report.bytes(rule)), secondary: true)
                }
            }
            line(report.items.isEmpty ? "Rien à supprimer" : "Total supprimable",
                 Fmt.bytes(report.totalBytes), secondary: false)
        }
    }

    private var biggest: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(report.items.count > Self.shown
                 ? "Les \(Self.shown) plus gros éléments sur \(report.items.count)"
                 : "Éléments")
                .font(.system(size: 10))
                .foregroundStyle(.tertiary)
            ForEach(report.items.prefix(Self.shown)) { item in
                HStack(spacing: 8) {
                    Text(item.display)
                        .font(.system(size: 11))
                        .lineLimit(1)
                        .truncationMode(.middle)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if item.count > 1 {
                        Text("\(item.count) fichiers")
                            .font(.system(size: 10))
                            .foregroundStyle(.tertiary)
                    }
                    Text(Fmt.bytes(item.bytes))
                        .font(.system(size: 11, design: .rounded))
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                        .frame(width: 60, alignment: .trailing)
                }
                .help(item.path)
            }
        }
    }

    @ViewBuilder
    private var keptNote: some View {
        let parts: [String] = [
            (.open, "ouvert"), (.active, "actif"), (.projectActive, "projet actif"),
            (.unverifiable, "non vérifiable"), (.recent, "récent"),
        ].compactMap { reason, label -> String? in
            let n = report.keptCount(reason)
            return n > 0 ? "\(n) \(label)\(n > 1 && reason != .projectActive && reason != .unverifiable ? "s" : "")" : nil
        }
        if !parts.isEmpty {
            Text("Gardés : " + parts.joined(separator: ", "))
                .font(.system(size: 10))
                .foregroundStyle(.tertiary)
        }
    }

    @ViewBuilder
    private var errorsNote: some View {
        let n = report.errors.count + report.errorOverflow
        if n > 0 {
            Text(report.errors.prefix(3).joined(separator: "\n") + (n > 3 ? "\n… et \(n - 3) autres" : ""))
                .font(.system(size: 10))
                .foregroundStyle(.orange)
                .textSelection(.enabled)
        }
    }

    private func line(_ label: String, _ value: String, secondary: Bool) -> some View {
        HStack {
            Text(label)
                .font(.system(size: 11, weight: secondary ? .regular : .semibold))
                .foregroundStyle(secondary ? .secondary : .primary)
            Spacer()
            Text(value)
                .font(.system(size: 11, weight: secondary ? .regular : .semibold, design: .rounded))
                .monospacedDigit()
                .foregroundStyle(secondary ? .secondary : .primary)
        }
    }
}

// MARK: - À propos

private struct AboutTab: View {
    @ObservedObject var app: AppState
    @State private var confirmReset = false

    private var version: String {
        Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "—"
    }

    var body: some View {
        VStack(spacing: 14) {
            Image(systemName: "internaldrive")
                .font(.system(size: 44, weight: .light))
                .foregroundStyle(Theme.color(app.severity))
                .padding(.top, 24)

            Text("DiskWatch").font(.system(size: 17, weight: .semibold))
            Text("Version \(version)").font(.system(size: 11)).foregroundStyle(.secondary)

            Text("Surveillance de l'espace disque et détection des dossiers qui gonflent.")
                .font(.system(size: 11))
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 40)

            VStack(spacing: 4) {
                stat("Relevés enregistrés", "\(app.history.count)")
                stat("Dossiers surveillés", "\(app.config.watchedPaths.count)")
                if let last = app.lastScan { stat("Dernière mesure", Fmt.age(last)) }
            }
            .padding(.top, 4)

            Spacer()

            HStack(spacing: 10) {
                Button("Ouvrir le dossier de données") { app.revealDataFolder() }
                Button("Rétablir tous les réglages") { confirmReset = true }
            }
            .font(.system(size: 11))
            .padding(.bottom, 18)
            .confirmationDialog("Rétablir tous les réglages par défaut ?",
                                isPresented: $confirmReset, titleVisibility: .visible) {
                Button("Rétablir", role: .destructive) { app.resetConfig() }
                Button("Annuler", role: .cancel) {}
            } message: {
                Text("Les seuils, fréquences, dossiers surveillés et réglages de nettoyage reviendront à leurs valeurs d'origine. L'historique est conservé.")
            }
        }
    }

    private func stat(_ label: String, _ value: String) -> some View {
        HStack(spacing: 6) {
            Text(label).foregroundStyle(.secondary)
            Text(value).monospacedDigit()
        }
        .font(.system(size: 11))
    }
}
