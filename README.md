# Linguine Helper

A screen-based fishing helper with fish keep rules and an optional Linguine leveler for Silly Linguine Cat Simulator Deluxe Online.

This is an experimental source release. Python 3.12 and Tesseract OCR are required.
The Linux version has been tested locally. Windows and macOS backends are implemented and await live game testing. Difficulty 10 all-Great results remain unverified.

## Start

- Windows — install Python and Tesseract OCR, then open start.bat. The launcher creates a virtual environment and installs Python dependencies.
- macOS — install Python and Tesseract OCR, then open start.command. Allow Screen Recording, Accessibility and Input Monitoring for the launching terminal or Python application, then restart.
- Linux — follow README.txt for the KDE Wayland portal requirements, then run setup.sh and start.sh.

Windows and macOS capture the primary display. Put the game there and use standard display scaling. Select the full game content, excluding black bars and window borders. The helper stops if the game moves, changes size or loses focus. F8 stops it.

If Tesseract is installed elsewhere, set TESSERACT_CMD to its executable path.

Recognition assets are included in assets.zip and unpacked on first launch. Extract the release into a writable folder.

## Fishing

Connect capture, select the game area, and verify recognition in Preview only.
Choose species to keep and protect. Unselected species can be sold when Preview only is disabled.
Keep rules take priority over food rules. Unknown species stay on screen.
A full backpack stops the helper when the current catch should be kept.

For leveling, select permitted food species and exact Linguine names in the leveling queue.
The leveler uses the normal game UI and owned items. Its full flow still needs live validation.

## Validation

42 local regression tests pass. CI checks Python compilation and artwork loading on Windows, macOS and Linux, with the full local regression suite on Linux.
CI checks do not establish that desktop permissions, timing or game interactions work on a specific computer.

Cast and Speed Bar use visible motion prediction. Reserved presses run before another frame is processed.
Tile Beats tracks simultaneous lanes and checks individual Great flashes.
See README.txt for scoring and local test details.

Game artwork and names belong to their respective owners. This helper is an independent project.
