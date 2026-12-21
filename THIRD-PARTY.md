# Third-party software

Swift Live Edit is MIT-licensed (see `LICENSE`). It uses the following software. None of it is copied into this repository.

## swift-syntax

- Project: <https://github.com/swiftlang/swift-syntax>, version 604.0.0 (pinned in `plugins/live-edit/generator/Package.swift`)
- Licence: Apache License 2.0 with the Swift Runtime Library Exception
- How it is used: Swift Package Manager fetches it on your Mac when the generator is first built from source. It is not
  vendored here and not redistributed by this repository.

## InjectionNext

- Project: <https://github.com/johnno1962/InjectionNext> by John Holdsworth, release 2.0.2RC6 (a pre-release)
- Licence: MIT, Copyright (c) 2024 John Holdsworth. The release bundles fishhook (BSD-3-Clause), Quick and Nimble
  (Apache-2.0), CwlPreconditionTesting (ISC), DLKit, InjectionLite, SwiftRegex5, SwiftTrace, Fortify and Popen (MIT); see
  InjectionNext's own repository for their notices.
- How it is used: **downloaded, never shipped.** On the first Run, Swift Live Edit asks you in chat, naming the URL, the size and
  the licence, and downloads `InjectionNext.zip` from the author's release page only if you say yes. The download is checked
  against a pinned size and sha256 (`plugins/live-edit/helper/pins.py`) and unpacked into
  `~/Library/Application Support/swift-live-edit/InjectionNext/<version>/`. This repository contains no copy of it.

## Maccy (tests only)

- Project: <https://github.com/p0deje/Maccy>, MIT
- How it is used: the tests and some code comments name it as a second real-world SwiftUI app that Swift Live Edit was tried on.
  No Maccy source or data is in this repository; the fixtures are original, shaped like the files such an app has.
