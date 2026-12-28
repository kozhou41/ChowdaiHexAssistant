# Hextech ARAM Cheat Sheet user guide

[Back to the project](../README.en.md) · [简体中文](guide.md)

## Before your first game

[Windows x64 download, release notes and checksums](https://github.com/yuejianli-z/Hextech-ARAM-Cheat-Sheet/releases/latest)

The interface and card recognition target Simplified Chinese. The Chinese menu labels below match the app. In these menus, 符文 refers to the Augments offered during the match.

1. **Download and run** the versioned EXE under Assets, such as `HextechAssistant-0.2.28.exe`. The first launch unpacks its runtimes, assets and offline database. You do not need to install Python or Node.js separately. You can compare the file's SHA-256 with `SHA256SUMS.txt` from the same release.
2. **Check OCR.** In 运行状态 (Status), check that Chinese OCR is ready and the win rate data is loaded. If OCR is missing, open 启动与诊断 → 中文识别 and click 安装 Windows 中文识别. Follow the Windows prompts. Installation may require internet access and system approval.
3. **Use Borderless mode.** In a match, go to **Esc → Video → Window Mode → Borderless → Confirm**. This lets the overlay appear above the game. The app reads this setting and leaves changes to you.
4. **Choose how the app starts and exits.** Both options under 启动与诊断 → 游戏联动 are on by default for a new installation. You can change either independently. Updates keep your preferences.

### Administrator access at launch

When you launch the installed app yourself or it opens with League, it requests administrator access if your Windows account supports elevation. Windows may ask you to approve this each time the app starts. If you decline, the app continues with standard permissions. It will not automatically prompt again for a separate keyboard helper during that session.

Check 运行状态 → 管理员权限 (Status → Administrator access).

- **已开启 (Enabled)** means the app itself is running as administrator. This helps it read information from an elevated League client and detect `~` in game.
- **普通权限 (Standard)** means champion select details or the `~` shortcut may be unavailable. To retry full access, quit from the system tray and reopen 周大海斗助手 from the Start menu.
- **仅按键检测 (Key detection only)** means only the component that detects `~` has administrator access. The main app still runs with standard permissions. When 授权按键检测 is available, you can request this limited option. You can also open the playbook from the round icon in game.

<details>
<summary>Verify the download and find your local installation</summary>

Open PowerShell in the download folder. Adjust the filename if needed.

```powershell
Get-FileHash -LiteralPath .\HextechAssistant-0.2.28.exe -Algorithm SHA256
```

Compare the entire hash for the same file and release. If it differs, do not run the file. Download it again from the release page.

The first manual launch saves a copy under `%LOCALAPPDATA%\LOLHextechAssistant\app` and adds 周大海斗助手 shortcuts to your desktop and Start menu. You can then use either shortcut. Deleting the download leaves the local copy in place. If you remove the desktop shortcut, the app respects that choice.

</details>

## When overlays appear

Overlays appear only in **ARAM: Mayhem**, including custom games set to that mode. They stay hidden in regular ARAM, Summoner’s Rift and Co-op vs. AI matches.

During champion select, the app first asks the League client for the mode, team and initial champion choices. If the client API is unavailable, it can check the current client’s Champ Select logs. Keep the selection window in the foreground so the app can match each candidate to its card. Once the match starts, the app checks the mode again through the in-game API. Overlays stay hidden until the mode is confirmed. The desktop database remains available.

### Tab, shop and playbook

- **Scoreboard.** Hold **Tab** to view a recommended build for your champion and release it to hide the strip. Press **← / →** to switch builds. The shop follows your selection. The strip does not accept clicks.
- **Shop.** The right column follows the current build’s purchase order. Check marks reflect your inventory in the game API. Sold items no longer count, and check marks may be missing if the app cannot read your inventory. Press **Shift + ← / →** in the shop or during Augment selection to switch builds.
- **Playbook.** Hold `~` to open it and release the key to hide it. Click the round icon on the right to pin it. Press **Esc** to close it.

Your champion, level and items come from the game API. Tab, the shop and the playbook display guides stored on your PC, statistical builds or personal builds you have enabled. The app can identify some active Augments in summoner spell slots, but the API does not provide a complete list of your picks. **Treat the Augments in the strip as suggestions.** Check the game itself to see what you have taken.

## Augment highlights

- **Arrows** mark the highest win rate in the hand. The comparison requires at least two regular Augments with data. A tie for first at one decimal place gets no arrows.
- **A beam** marks a core Augment in the current build. With no build selected, the app checks the builds shown in the match. Alternatives alone do not trigger a beam.
- **An ability upgrade flash** marks a card that meets both conditions.

The app reads card names locally and checks again after a reroll. Some details may appear later while cards are changing or their names are covered. Sparkles on the card frame remain after the initial animation. The blue hover outline has its own setting.

In 助手设置 → 符文选卡, preview card layouts, choose full, static or no recommendation effects, and control sound and volume separately. Under 选人与加载 and 局内显示, you can toggle bench ranks, team win rates, build suggestions, loading data, the Tab strip and the shop panel.

## Reading the numbers

**The win rate for an Augment counts matches where the champion still held it at the end of the game.** If a quest transforms one Augment into another, the two have separate records. If the original has no data, the app marks it as missing.

| Metric | What it compares |
| --- | --- |
| 持有率 · Hold rate | The share of a champion's games in the sample that ended with this Augment. |
| 同档位次 · Tier rank | Regular Augments on the same champion within one tier, ranked by win rate. Fifth in Prismatic and fifth in Gold come from different lists. Themed abilities and event options stay outside regular rankings. |
| 同档差 · Tier difference | This Augment's win rate minus the simple average for the champion's other regular Augments in that tier with enough samples. Each eligible Augment counts equally. |
| 英雄差 · Champion difference | This champion's win rate with the Augment minus the pooled win rate of all other champions holding the same Augment. |
| 胜率差 · Database and playbook | This champion's win rate with the Augment minus the champion's overall win rate. |

**1 pt means one percentage point.** In the database example, Draven wins 51.3% overall and 64.8% when he finishes with 弹跳蜜蜂. The difference is **+13.5 pt**. Players, team compositions and game states vary. The difference cannot predict how much a single pick will change your odds.

**“!” marks fewer than 3,000 observations.** A small sample can still lead the current hand. It does not displace well-sampled Augments on the regular tier leaderboard. Its own rank uses all observed regular Augments in that tier. Missing data does not imply a zero win rate.

## Find a guide or make your own

- **Start with a champion.** In 数据库 → 英雄, filter by role or search by champion name, title or alias. Compare Augments by tier on the left and browse builds, alternatives, purchase order and guide credits on the right.
- **Start with an Augment.** In 数据库 → 符文, search by name, mechanic or effect. See which champions often finish games with it and how those games turn out.
- **Make a build.** On a champion page choose 复制 (Copy) or ＋ 新建 (New). Edit core picks, alternatives, items and strategy. Choose 存为草稿 (Save draft) or 保存并上场 (Save and enable). You can set a default for the champion. Personal builds stay on this PC, with up to four active per champion.

Version 0.2.28 includes China server patch 16.24, data batch 28, through 18 December 2026 at 01:00 Beijing time (UTC+8). It covers **173 champions and 238 Augments**. There are 216 champion-specific guide entries across 104 champions, plus one statistical fallback for every champion, for **389 entries**. The 69 champions without authored guides still have a fallback.

The database keeps the complete list. In a match, up to five builds appear. Guides and enabled personal builds share the first four slots. The final slot is reserved for 高胜率组合, a fallback based on individual Augment and item statistics. **There is no measured win rate for the build as a whole.**

<details>
<summary>See the statistical fallback on the last tab</summary>

![Draven’s statistical fallback and its source credit](images/hero.png)

</details>

## Startup, performance and exit

- **Launch with League.** At Windows sign-in a small launcher waits for the League client to open, then starts the companion.
- **Exit with League.** Once the client has run and both the client and match have closed, a notification appears for about three seconds before the app exits. You can browse the database independently if you have not opened League.
- **Check resource use.** 启动与诊断 → 性能监测 shows current, average and peak CPU and memory use for the companion, plus a breakdown by game phase. It excludes the game. CPU percentages use total system capacity. Memory defaults to the private working set and is labeled when it includes shared memory. Compare similar game phases over similar sampling periods.
- **Pause or exit.** Check 暂停识别与推荐 under 运行状态 to hide the overlays temporarily. Minimizing or closing the main window sends the app to the system tray. Choose 退出助手 in the tray menu to exit. Turn off automatic launch first if you want it to stay closed next time League opens.

## Updates and troubleshooting

**Upgrading from 0.1.94.** Click 下载新版 0.2.28 in the lower left or use the notification to open GitHub. Download the new EXE from Assets on the [release page](https://github.com/yuejianli-z/Hextech-ARAM-Cheat-Sheet/releases/latest) and save any pending edits. Run the new EXE and check that the version in the lower left reads 0.2.28. You can leave the old app open and skip uninstalling it. If you see a message that the old app is still running, quit it from the system tray and reopen the new EXE.

**How does 0.2.28 update?** The installed app checks once when you start it manually or it launches with League. Restoring the window from the system tray does not repeat the check. Hover over 检查程序更新 at the bottom left for the last result or click it to check again. Progress appears below the button and in a notification at the bottom right. If a new version is available, the app displays download progress, verifies the file and restarts automatically. This can happen during a match. Overlays may disappear briefly while League keeps running. Save or cancel any build edits first. If game data is syncing, the app update waits for it to finish.

**What if the download fails?** Starting with 0.2.28, the app can retry a temporary version check failure after trying the backup endpoint. It can retry the package request twice before the transfer starts. Wait before retrying if GitHub limits requests. If your old app cannot download the update, run the new EXE from the [official releases](https://github.com/yuejianli-z/Hextech-ARAM-Cheat-Sheet/releases/latest) without uninstalling first.

**What happens to my settings and old versions?** Under the same Windows account, the new version keeps saved settings and personal builds. If launch with League was enabled, it now opens the new version. If it was off, it stays off. Once the new version starts successfully, it cleans up verified older installations and caches. Downloaded EXEs, copies you made elsewhere and files still in use may remain. Use 周大海斗助手 in the Start menu going forward. If the download or verification fails, the current version stays in place.

**Game data.** [GitHub Actions](https://github.com/yuejianli-z/Hextech-ARAM-Cheat-Sheet/actions) checks upstream hourly. Verified statistics and matching game definitions go to the [data branch](https://github.com/yuejianli-z/Hextech-ARAM-Cheat-Sheet/tree/data). The app checks hourly while idle and keeps the last valid copy during a match or if a download fails. The date in the footer is the statistical cutoff, not the time of the last check. The Data Updates page (启动与诊断 → 数据更新) shows the time, batch and last 50 local sync results, including checks that found no new data. New builds from creators are curated separately.

After a verified sync, recommendations drop unavailable augments and completed items with no current data. They return when data is available again. The app clears expired snapshots and keeps the current, previous and pending batches. Saved personal builds stay intact.

| Symptom | First checks |
| --- | --- |
| No EXE in the ZIP | Get the versioned EXE under Assets on the [release page](https://github.com/yuejianli-z/Hextech-ARAM-Cheat-Sheet/releases/latest). The source archives contain no executable. |
| Missing resources or a checksum error | Compare the EXE with SHA256SUMS.txt for that exact version. Download it again if the hash differs. If it matches, report the exact error, app version and free space on the system drive. |
| App update check fails | Try the [version file](https://raw.githubusercontent.com/yuejianli-z/Hextech-ARAM-Cheat-Sheet/main/assistant-latest.json) and [release page](https://github.com/yuejianli-z/Hextech-ARAM-Cheat-Sheet/releases/latest) in a browser. Include which links opened and the exact error. Data sync has its own log under 启动与诊断 → 数据更新. |
| Frame drops | In a custom ARAM: Mayhem match, compare the same scene with the app running, recognition paused and the app completely closed. Keep resolution, refresh rate and FPS cap fixed. Note whether drops persist or only occur during Augment picks, Tab or shopping. |
| Game security warning | Exit the app, record the error code and time, and contact official game support. Mention whether the same warning occurred with the assistant closed. Keep security components enabled and avoid adding exceptions. |
| Overlays are missing | Confirm that the match is ARAM: Mayhem. Check whether recognition is paused, the game is in Borderless mode and the relevant panel is enabled in 助手设置. |
| Cards appear without highlights | Check OCR, data status and effect settings. Wait for recognition after rerolling. Ties, missing comparisons and a lack of core matches can leave cards unmarked. |
| Launching or exiting with League fails | Open the client, click 重新检测 under 启动与诊断 → 游戏联动 and check the two independent switches. |
| Holding `~` does nothing | Bring the game to the foreground and check 运行状态 → 管理员权限. If available, choose 授权按键检测 to authorize just the keyboard helper. You can also open the playbook from the round icon on the right. |

## Uninstall

1. Open 启动与诊断 → 卸载, or find 周大海斗助手 under Apps in Windows Settings and choose Uninstall.
2. **Personal settings and builds are permanently deleted by default.** Check 保留个人设置和自建套路 to keep them for a future installation.
3. Choose 一键卸载, review the message and click 确认卸载. The app exits and removes verified installations for the current Windows user, launch integration, shortcuts, caches and logs. League, WeGame and Windows OCR stay installed.

The uninstaller also checks the top level of Desktop and Downloads for original installers. It removes only copies whose names and contents match a known package. Copies in subfolders or elsewhere, and files the app cannot verify, may remain. If removal is incomplete, quit any old versions and follow the prompt to retry. Deleting only the downloaded EXE or a shortcut leaves the installed app and launch integration in place.

## Local data and feedback

The app reads local League interfaces, Champ Select logs and the saved window mode. Windows OCR reads card names locally. The app draws separate overlays without changing game files or injecting code into the game. After recognition failures, it can retain up to eight sets of cropped images and text locally. [Storage, network requests and startup settings (Chinese)](privacy.md)

Update requests do not require a GitHub account or include your game account, screen images, logs or personal builds. “Star on GitHub” opens the repository in your browser. The app does not collect a GitHub username or check star status. Starring is optional.

When [reporting an issue or proposing a guide](https://github.com/yuejianli-z/Hextech-ARAM-Cheat-Sheet/issues), include the app version, data batch, champion, Augment, resolution and steps to reproduce. Crop screenshots and cover usernames, chat, account details and local paths. For guides, include the patch, core and alternative Augments, purchase order, strategy and source.

Developers can consult [Build instructions](../BUILD.md) and [Data updates and tests](../cloud/README.md), both in Chinese. Rebuilding requires the matching release EXE for its third-party runtimes and prepared assets.

## License and credits

**Free for personal use only. No commercial use.** The [personal non-commercial license](../LICENSE) lets you inspect the project's own source and study, compile, test and use the software on personal devices. You may share the official page and download links. Your rights to view and fork the repository under GitHub's terms remain unchanged.

Without prior written permission from the relevant rights holders, you may not commercialize the project's own source, software or modified versions. This includes selling the software or access, charging for installation, bundling it for sale, integrating it into paid products or offering paid services based on it. This license does not grant permission to publish modified versions or redistribute installers.

Statistics come from [czgreat/aramhex-data](https://github.com/czgreat/aramhex-data) under [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/). The companion normalizes fields, links champions with Augments, calculates differences and sorts results. Third-party code, game assets, data and guides retain their own terms and permissions. Individual guides credit their sources where available. Game names, logos and assets belong to their respective rights holders. See [Third-party notices](../THIRD_PARTY.md).
