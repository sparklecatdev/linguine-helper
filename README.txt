LINGUINE HELPER — FISHING + OPTIONAL LEVELING
Built for the locally installed Beta v200 on Linux/KDE Wayland with an XWayland game window.

LAUNCH
Open start.sh in this folder, or run it from a terminal. Dependencies have already been prepared in this chat's workspace.
If moving the folder elsewhere, run setup.sh first. Native system packages needed are listed in requirements.txt.

FIRST RUN
1. Open Silly Linguine Cat Simulator Deluxe Online.
2. In the helper, choose "1 · Connect screen + controls" and select the game's monitor and allow keyboard/pointer access in the desktop chooser.
3. Bring the game into view. Choose "2 · Select game area" in the helper and drag around only the 16:9 game content, excluding the title bar and black bars.
   The helper window must not cover the game content while selecting the rectangle or while the bot runs.
4. Set fish rules. All fish initially default to Keep/protect.
5. Enter a fishing spot in the game. Start fishing with Preview only checked to verify recognition. This mode sends no gameplay keys or clicks.
6. Stop, uncheck Preview only, and press Start fishing when ready.

For a bounded live check, use Test one catch. It navigates to Linguine Lake if needed,
keeps one fish, and stops after confirming the game returns to Cast. This test sends
normal gameplay controls and does not run the leveler or use your sell rules.

FISHING GRADES
The helper aims for Great on Cast, Speed Bar, Circle Selector, Tile Beats and Quick Letter Type.
It predicts Cast and Speed Bar crossings from the visible selector and target. Once it reserves
a press, it sends that press before reading another frame. If Cast never offers a reliable
window, the helper stops after 24 seconds and leaves Cast on screen.
It tracks Tile Beats lanes independently, including notes that arrive together. It checks the
individual lane flashes when two grade words overlap.
Watch the log after each catch for Great, Alright, Bad and unverified hits.
If the individual flashes are unclear, the log can still mark a hit unverified.

FISH RULES
Keep & protect: Keep this species. Never feed it to a Linguine.
Feed: Keep this species for the auto-leveler. These are only kept while automatic leveling is enabled.
Neither: Sell this species after identification.
Keep and Feed are mutually exclusive. Fish with zero nutrition cannot be used as food.
The bot stops rather than selling an unidentified fish. It stops at a full backpack if the current catch should be kept, leaving the catch untouched.
Rules apply by species, not individual fish quality/modifiers. If you have a prized specimen of a food species, protect that entire species before enabling feeding.

AUTO-LEVELER
Add exact Linguine names to the queue in the Auto-leveler tab.
Mark appropriate fish as Feed. Protected fish are never used.
Enable automatic visits between fishing batches, choose the catch interval and return fishing spot, or use Run leveler only.
The queue uses Team Builder's Collection search and the normal Level Up popup.
It confirms the target name before feeding. It raises targets toward level 20 using actual owned items.
Targets below level 10 are skipped unless compatible-cookie feeding is enabled.
No cookies or fish are created. Keep/protected fish are never fed by the helper.
Clear Collection filters that would hide queued targets. Unknown or unreadable controls stop the routine rather than guessing.

STOPPING
Press F8 to stop, press Stop in the helper, or switch away from the game to pause.
Stop is checked between actions. A currently running text-recognition operation may take a moment to return.
Keep the game in the same size and position after calibration. Recalibrate after moving or resizing it.
Custom Tile Beats keys and the alternate colorblind palette are not calibrated by this build: use default 1/2/3 and normal minigame colors.
Changes to fish/leveler selections apply on the next Start; settings are snapshotted for a running session.

VALIDATION
Forty-one offline tests cover all six letter sprites, simultaneous tiles and grade flashes, bar
crossings, moving rings, scheduled input priority, capture guards and the existing fish and leveler rules.
Live tests at Linguine Lake recorded Great on Cast and all-Great rounds in Speed Bar (8/8), Circle Selector (5/5), Tile Beats (7/7), and Quick Letter Type (4/4).
Replay of a difficulty 10 capture scheduled Cast and all five Circle Selector presses, including
two presses the earlier live run dropped. An all-Great live round at difficulty 10 still needs
verification. Other display layouts and the leveler also still need end-to-end testing.
The helper is external desktop automation. The separate anti-cheat report describes the client checks found; automation permission or immunity from moderation is not established.

FILES AND PRIVACY
Only this helper's own configuration is saved here. It does not read or write game saves or process memory.
Gameplay through normal controls will naturally update the game's progress and saves.
Screen sharing is handled locally by the desktop portal and PipeWire. No screenshot upload or remote bot service is implemented.
Recognition artwork was extracted from the user's local game installation for this helper.
English recognition data comes from tesseract-ocr/tessdata_fast (Apache 2.0).
