import AppKit

// Mode ligne de commande : un passage de nettoyage, puis on quitte. Avant toute
// création d'application — pas de barre de menus, et le contrôle d'instance unique
// (propre à l'application) ne s'applique pas.
if CommandLine.arguments.contains("--clean") {
    exit(CleanupCLI.run(CommandLine.arguments))
}

// Agent de barre de menus : aucune icône dans le Dock, aucune fenêtre au lancement.
// Le code de premier niveau n'est pas isolé sur l'acteur principal alors que le
// contrôleur l'est ; NSApplicationMain garantit pourtant qu'on y est déjà.
let application = NSApplication.shared
let controller = MainActor.assumeIsolated { AppController() }
application.delegate = controller
application.setActivationPolicy(.accessory)
application.run()
