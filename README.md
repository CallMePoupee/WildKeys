# WildKeys

by [Charlotte Chapdelaine](https://github.com/CallMePoupee) ([@CallMePoupee](https://github.com/CallMePoupee))

## Why WildKeys?

Many AI tools and websites do not support wildcard syntax. WildKeys provides a simple alternative by inserting a randomly selected entry from one of your wildcard lists with a single hotkey.

Because WildKeys works independently of the target application, it can be be used anywhere keyboard input is accepted. This makes it compatible with virtually any software, including AI websites, desktop applications, browsers, and automation tools.

## How It Works

1. Create one or more text files containing your wildcard entries, with one entry per line.
2. Create one or more pages in the left panel, then add shortcuts to each page.
3. Assign each list to a global hotkey.
   - Shortcuts are fully customizable (for example: `Ctrl+Shift+1`, `Alt+F2`, `Ctrl+Alt+Q`).
4. Place the cursor anywhere text can be entered.
5. Press the assigned hotkey.
6. WildKeys inserts a randomly selected line from the associated text file.

Use **Export** above the shortcut deck to save your shortcuts and their lists as a JSON file. Use **Import** to add shortcuts from an export. Existing shortcuts are kept, and imported shortcuts with a key combination already in use are skipped.

## Installation

Download the latest release from the [Releases page](https://github.com/CallMePoupee/WildKeys/releases).

- **Installer:** Run `WildKeys-Setup.exe` and follow the installation instructions.
- **Portable:** Extract `WildKeys-Portable.zip` and run `WildKeys.exe` from the extracted folder. Keep the accompanying `_internal` folder next to the executable.

Both versions store your shortcut data in `%LOCALAPPDATA%\WildKeys`.

## Requirements

* Windows 10 or later

## License

```
MIT License

Copyright (c) 2026 Charlotte Chapdelaine (CallMePoupee)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
