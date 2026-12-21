"""The sample app (`tests/fixtures/apps/ordinary`) and its variants, made from the same source (plan 10, step 2).

`make(variant, dest)` copies the app into `dest` and changes only what the variant needs. An edit names the
exact text it replaces and fails if that text isn't there exactly once; a file replaced whole (only the Core
Data model and its welcome notes) is checked first for what it replaces. So the fixture can't drift away from
its variants unnoticed. Nothing here builds, launches or reads data: tests do that themselves.
"""

from __future__ import annotations

import shutil
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "fixtures" / "apps" / "ordinary"
REFUSALS = SOURCE.parents[1] / "refusals"  # files the variants of plan 10 step 10 add
BUNDLE_ID = "dev.live-edit.ordinary"
APP_GROUP = "group.dev.live-edit.ordinary"

APP = "Ordinary/OrdinaryApp.swift"
IGNORED = ("build", "DerivedData", "xcuserdata", "*.xcuserstate")  # what isn't the app's source, as its .gitignore
PROJECT = "Ordinary.xcodeproj/project.pbxproj"

_MODEL_CONTAINER = """    var sharedModelContainer: ModelContainer = {
        let schema = Schema([
            Note.self,
        ])
        let modelConfiguration = ModelConfiguration(schema: schema, isStoredInMemoryOnly: false)

        do {
            return try ModelContainer(for: schema, configurations: [modelConfiguration])
        } catch {
            fatalError("Could not create ModelContainer: \\(error)")
        }
    }()
"""

_SETTINGS = """
        Settings {
            SettingsView()
        }
"""

_WINDOW_GROUP = """        WindowGroup {
            ContentView()
        }
        .modelContainer(sharedModelContainer)
"""


def _edit(root: Path, rel: str, old: str, new: str, count: int = 1) -> None:
    path = root / rel
    text = path.read_text()
    found = text.count(old)
    if found != count:
        raise AssertionError(f"{rel}: expected {count} of {old!r}, found {found}")
    path.write_text(text.replace(old, new))


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _rewrite(root: Path, rel: str, expected: str, text: str) -> None:
    """Replaces a whole file, after checking it still holds `expected` (what the variant changes there)."""
    if expected not in (root / rel).read_text():
        raise AssertionError(f"{rel}: expected {expected!r} before rewriting it")
    _write(root, rel, text)


def _add_target_setting(root: Path, line: str) -> None:
    """Adds one build setting to the target's Debug and Release (both carry the bundle id)."""
    _edit(root, PROJECT, f'\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = "{BUNDLE_ID}";\n',
          f'\t\t\t\t{line}\n\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = "{BUNDLE_ID}";\n', count=2)


def _sandbox_off(root: Path) -> None:
    _edit(root, PROJECT, "ENABLE_APP_SANDBOX = YES;", "ENABLE_APP_SANDBOX = NO;", count=2)
    _edit(root, PROJECT, "\t\t\t\tENABLE_USER_SELECTED_FILES = readonly;\n", "", count=2)


def _core_data(root: Path) -> None:
    # The model and its welcome notes are what Core Data changes; everything else is edited in place.
    _rewrite(root, "Ordinary/Note.swift", "@Model", _CORE_DATA_NOTE)
    _rewrite(root, "Ordinary/WelcomeNotes.swift", "FetchDescriptor<Note>()", _CORE_DATA_WELCOME)
    _write(root, "Ordinary/Ordinary.xcdatamodeld/Ordinary.xcdatamodel/contents", _CORE_DATA_MODEL)
    _write(root, "Ordinary/Persistence.swift", _CORE_DATA_PERSISTENCE)
    _edit(root, APP, "import SwiftData\n", "")
    _edit(root, APP, _MODEL_CONTAINER, "    let persistenceController = PersistenceController.shared\n")
    _edit(root, APP, ".modelContainer(sharedModelContainer)",
          ".environment(\\.managedObjectContext, persistenceController.container.viewContext)")
    view = "Ordinary/ContentView.swift"
    _edit(root, view, "import SwiftData\n", "import CoreData\n")
    _edit(root, view, "@Environment(\\.modelContext) private var modelContext",
          "@Environment(\\.managedObjectContext) private var modelContext")
    _edit(root, view, "@Query(sort: [SortDescriptor(\\Note.created, order: .reverse)]) private var notes: [Note]",
          "@FetchRequest(sortDescriptors: [SortDescriptor(\\Note.created, order: .reverse)]) private var notes: FetchedResults<Note>")
    _edit(root, view, "let note = Note(title: \"New Note\")\n        modelContext.insert(note)\n",
          "let note = Note(context: modelContext, title: \"New Note\")\n")
    _edit(root, "Ordinary/NoteRow.swift", "    let note: Note\n", "    @ObservedObject var note: Note\n")
    _edit(root, "Ordinary/NoteDetail.swift", "@Bindable var note: Note", "@ObservedObject var note: Note")


def _two_windows(root: Path) -> None:
    _edit(root, APP, "        Settings {\n", """        Window("Pinned Notes", id: "pinned") {
            PinnedNotesView()
        }
        .modelContainer(sharedModelContainer)

        Settings {
""")
    _write(root, "Ordinary/PinnedNotesView.swift", """import SwiftData
import SwiftUI

struct PinnedNotesView: View {
    @Query(filter: #Predicate<Note> { $0.pinned }, sort: \\Note.created) private var notes: [Note]

    var body: some View {
        List(notes) { note in
            NoteRow(note: note)
        }
        .frame(minWidth: 240, minHeight: 200)
    }
}
""")


def _app_group(root: Path) -> None:
    _edit(root, APP, "ModelConfiguration(schema: schema, isStoredInMemoryOnly: false)",
          f'ModelConfiguration(schema: schema, isStoredInMemoryOnly: false, groupContainer: .identifier("{APP_GROUP}"))')
    _write(root, "Ordinary.entitlements", f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>com.apple.security.application-groups</key>
	<array>
		<string>{APP_GROUP}</string>
	</array>
</dict>
</plist>
""")
    _add_target_setting(root, "CODE_SIGN_ENTITLEMENTS = Ordinary.entitlements;")
    # Doesn't build without a development team: an App Group needs a provisioning profile, with automatic or
    # manual signing [seen: Xcode 27, 17 Dec 2026]. A real app of this shape has one. The variant is there to
    # be read and refused before any build (plan 10 step 10), never to run.


def _document_group(root: Path) -> None:
    _edit(root, APP, _WINDOW_GROUP, """        DocumentGroup(newDocument: NoteDocument()) { file in
            NoteDocumentEditor(document: file.$document)
        }
""")
    _write(root, "Ordinary/NoteDocument.swift", """import SwiftUI
import UniformTypeIdentifiers

struct NoteDocument: FileDocument {
    static let readableContentTypes: [UTType] = [.plainText]
    var text = ""

    init() {}

    init(configuration: ReadConfiguration) throws {
        text = configuration.file.regularFileContents.flatMap { String(data: $0, encoding: .utf8) } ?? ""
    }

    func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
        FileWrapper(regularFileWithContents: Data(text.utf8))
    }
}

struct NoteDocumentEditor: View {
    @Binding var document: NoteDocument

    var body: some View {
        TextEditor(text: $document.text)
            .padding()
    }
}
""")


def _menu_bar_only(root: Path) -> None:
    _edit(root, APP, _WINDOW_GROUP, """        MenuBarExtra("Ordinary", systemImage: "note.text") {
            ContentView()
                .frame(width: 520, height: 360)
        }
        .menuBarExtraStyle(.window)
        .modelContainer(sharedModelContainer)
""")
    _edit(root, APP, _SETTINGS, "")  # nothing of the app's own but the menu bar item (plan 10 step 10)
    _add_target_setting(root, "INFOPLIST_KEY_LSUIElement = YES;")


def _custom_panel(root: Path) -> None:
    _edit(root, APP, "struct OrdinaryApp: App {\n",
          "struct OrdinaryApp: App {\n    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate\n\n")
    _edit(root, APP, "    var sharedModelContainer: ModelContainer = {", "    static let sharedModelContainer: ModelContainer = {")
    _edit(root, APP, _WINDOW_GROUP + "\n", "")
    _write(root, "Ordinary/AppDelegate.swift", """import AppKit
import SwiftData
import SwiftUI

/// Opens the notes in a panel of its own, the way an app with an AppKit shell does.
final class AppDelegate: NSObject, NSApplicationDelegate {
    private var panel: NSPanel?

    func applicationDidFinishLaunching(_ notification: Notification) {
        let panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 560, height: 380),
                            styleMask: [.titled, .closable, .resizable, .utilityWindow],
                            backing: .buffered, defer: false)
        panel.title = "Ordinary"
        panel.contentView = NSHostingView(rootView: ContentView().modelContainer(OrdinaryApp.sharedModelContainer))
        panel.center()
        panel.makeKeyAndOrderFront(nil)
        self.panel = panel
    }
}
""")


def _ios_only(root: Path) -> None:
    _edit(root, PROJECT, "SDKROOT = macosx;", "SDKROOT = iphoneos;", count=2)
    _edit(root, PROJECT, "MACOSX_DEPLOYMENT_TARGET = 15.0;", "IPHONEOS_DEPLOYMENT_TARGET = 18.0;", count=2)


def _own_main(root: Path) -> None:
    shutil.copy(REFUSALS / "OwnMain.swift", root / "Ordinary/OwnMain.swift")


def _menu_bar_panel(root: Path) -> None:
    _menu_bar_only(root)  # Maccy's shape: a menu bar item, and a panel of the app's own
    shutil.copy(REFUSALS / "FloatingPanel.swift", root / "Ordinary/FloatingPanel.swift")


def _local_package(root: Path) -> None:
    """A local package with a preview app and a tool of its own: a `@main` and a `main.swift` that aren't the app's."""
    shutil.copytree(REFUSALS / "NotesKit", root / "NotesKit")
    reference = "A1A1A1A1A1A1A1A1A1A1A1A1"
    _edit(root, PROJECT, "/* Begin XCBuildConfiguration section */", f"""/* Begin XCLocalSwiftPackageReference section */
		{reference} /* XCLocalSwiftPackageReference "NotesKit" */ = {{
			isa = XCLocalSwiftPackageReference;
			relativePath = NotesKit;
		}};
/* End XCLocalSwiftPackageReference section */

/* Begin XCBuildConfiguration section */""")
    _edit(root, PROJECT, "\t\t\tmainGroup = ", f"""\t\t\tpackageReferences = (
				{reference} /* XCLocalSwiftPackageReference "NotesKit" */,
			);
			mainGroup = """)


VARIANTS = {
    "ios-only": _ios_only,
    "own-main": _own_main,
    "menu-bar-panel": _menu_bar_panel,
    "local-package": _local_package,
    "sandbox-off": _sandbox_off,
    "core-data": _core_data,
    "two-windows": _two_windows,
    "app-group": _app_group,
    "document-group": _document_group,
    "menu-bar-only": _menu_bar_only,
    "custom-panel": _custom_panel,
}

# Variants that aren't built for the Mac: one needs a development team (see its comment), one is an iPhone app.
NOT_BUILT = {"app-group", "ios-only"}


def make(variant: str | None, dest: Path) -> Path:
    """Copies the sample app into `dest` (which must not exist yet) as `variant`, or as it is for None."""
    if variant is not None and variant not in VARIANTS:
        raise ValueError(f"no variant {variant!r}; there are {', '.join(VARIANTS)}")
    shutil.copytree(SOURCE, dest, ignore=shutil.ignore_patterns(*IGNORED))
    if variant is not None:
        VARIANTS[variant](dest)
    return dest


_CORE_DATA_MODEL = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<model type="com.apple.IDECoreDataModeler.DataModel" documentVersion="1.0" lastSavedToolsVersion="1" systemVersion="1" minimumToolsVersion="Automatic" sourceLanguage="Swift" userDefinedModelVersionIdentifier="">
    <entity name="Note" representedClassName="Note" syncable="YES">
        <attribute name="created" attributeType="Date" usesScalarValueType="NO"/>
        <attribute name="pinned" attributeType="Boolean" defaultValueString="NO" usesScalarValueType="YES"/>
        <attribute name="text" attributeType="String" defaultValueString=""/>
        <attribute name="title" attributeType="String" defaultValueString=""/>
    </entity>
</model>
"""

_CORE_DATA_NOTE = """import CoreData

@objc(Note)
final class Note: NSManagedObject, Identifiable {
    @NSManaged var title: String
    @NSManaged var text: String
    @NSManaged var created: Date
    @NSManaged var pinned: Bool

    @nonobjc class func fetchRequest() -> NSFetchRequest<Note> {
        NSFetchRequest<Note>(entityName: "Note")
    }

    convenience init(context: NSManagedObjectContext, title: String, text: String = "", created: Date = .now,
                     pinned: Bool = false) {
        self.init(context: context)
        self.title = title
        self.text = text
        self.created = created
        self.pinned = pinned
    }
}
"""

_CORE_DATA_WELCOME = """import CoreData

/// The notes a new library starts with. Inserted once, when the store holds no notes at all.
enum WelcomeNotes {
    static func insertIfEmpty(into context: NSManagedObjectContext) {
        let count = (try? context.count(for: Note.fetchRequest())) ?? 0
        guard count == 0 else { return }
        _ = Note(context: context, title: "Welcome", text: "Notes stay on this Mac.", pinned: true)
        _ = Note(context: context, title: "Groceries", text: "Oats, lemons, coffee")
        _ = Note(context: context, title: "Ideas", text: "A shelf for the hallway")
        try? context.save()
    }
}
"""

_CORE_DATA_PERSISTENCE = """import AppKit
import CoreData

/// Unlike SwiftData's main context, Core Data's view context saves only when told to. So a change is saved
/// once the event that made it is over, and anything left once more as the app quits.
final class PersistenceController {
    static let shared = PersistenceController()

    let container: NSPersistentContainer
    private var saveScheduled = false

    init(inMemory: Bool = false) {
        container = NSPersistentContainer(name: "Ordinary")
        if inMemory {
            container.persistentStoreDescriptions.first!.url = URL(fileURLWithPath: "/dev/null")
        }
        container.loadPersistentStores { _, error in
            if let error {
                fatalError("Unresolved error \\(error)")
            }
        }
        container.viewContext.automaticallyMergesChangesFromParent = true
        NotificationCenter.default.addObserver(
            forName: .NSManagedObjectContextObjectsDidChange, object: container.viewContext, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.scheduleSave() }
        }
        NotificationCenter.default.addObserver(
            forName: NSApplication.willTerminateNotification, object: nil, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.save() }
        }
    }

    /// Typing a title changes the note on every key: one save per pass of the main loop, not one per change.
    private func scheduleSave() {
        guard !saveScheduled else { return }
        saveScheduled = true
        DispatchQueue.main.async { [weak self] in
            self?.saveScheduled = false
            self?.save()
        }
    }

    func save() {
        let context = container.viewContext
        guard context.hasChanges else { return }
        do {
            try context.save()
        } catch {
            NSLog("Ordinary couldn't save its notes: \\(error)")
        }
    }
}
"""
