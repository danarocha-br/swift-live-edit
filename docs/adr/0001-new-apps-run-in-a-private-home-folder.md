---
status: accepted
---

# New apps run in a private home folder, checked by a guard in the app

Swift Live Edit must keep an app off its real data, and on 8 Nov 2026 we chose one hand-written line at the place each app builds its data path, over moving the app's whole home folder, which was untested and could fail without anyone noticing. An app that lets SwiftData choose its own path has no such place, so new apps are started with `CFFIXED_USER_HOME` pointing at a private folder instead. A guard that live-edit inserts as the first stored property of the copy's `@main` App stops the app, before the App's own code opens any data, unless its home folder really is the private one.

## Considered options

- **Only the inserted line, as decided on 8 Nov.** Kept for any app whose config has a redirect entry. Not used for ordinary apps: `.modelContainer(for:)` names no path to put it on.
- **The private home folder without a guard.** Rejected, for the reason of 8 Nov: if macOS ignored the variable, the app would open the real data.
- **Writing a store path into the app's SwiftData or Core Data call.** Rejected: there are many ways to write that call, and each one missed opens the real data.

## Consequences

- `CFFIXED_USER_HOME` isn't documented by Apple. If a macOS release stops honouring it, the guard stops every app that uses it. The data stays safe, but live-edit won't run those apps until it's replaced.
- It moves everything the app finds through its home folder, not only its database. Files other than the database start empty.
- It doesn't move UserDefaults, the Keychain or App Group folders. An unsandboxed app shares the first two with the real app, as before; a sandboxed one shares only the Keychain. Apps that keep data in an App Group folder are refused.
- The two ways are never mixed or swapped automatically. Each app's config says which one it uses, and a failure is a stop, not a switch to the other.
- The guard can't come before code that runs while the process loads. The check after launch is the only layer there.
- It depends on InjectionNext accepting the moved home folder. It does, as long as the private folder is inside the user's real home.
