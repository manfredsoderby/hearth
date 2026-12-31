# Party games

## Start a party
1. Install and start this app.
2. On the TV: Hearth home screen → Play → Party games. (Any browser on the home network works too: `http://<hub>:8177/tv`.)
3. Guests join the home Wi-Fi and scan the QR code. No app to install.
4. The first person to join is the host and picks the games on their phone. The TV remote can pick from the menu too (arrows, then OK) once enough players have joined.

## Games
| Game | Players | In short |
|---|---|---|
| Quiz | 2+ | Six starters; the first right answer wins 10 points and three bonus questions. Too strict a judge: the other player can count it. |
| Connections | 2+ | A wall of sixteen words each, two minutes, then name each link; the other player judges. |
| Colour Match | 2+ | Five guesses each, picked from a searchable list with swatches; closest takes the round. |
| Two of Us | 2+ | One picks their own answer out of four, the other guesses it. |
| Would You Rather | 2+ | Pick one of two, and with two players guess the other's pick. Skip any, or ban it for good. |
| Never Have I Ever | 2+ | Say whether you have, and with two players guess whether the other has. |
| Fishbowl | 4+ | Everyone puts 3 things in the bowl. Two teams, three rounds: describe, one word, charades. |
| Fake Artist | 3+ (best 5+) | Everyone but one knows the word. Each draws one line, twice. Find the fake. |
| Get to Know You | 3+ | Answer a question secretly, then guess who wrote each answer. |
| Puffer Party | | Shows a QR code to Krillion's own site. Needs internet on the phones. |

## Options
- `wifi_name`, `wifi_password`: the TV then also shows a "join the Wi-Fi" code. Anyone who sees the TV can join that network, so use a guest network only if it can reach the hub.
- `public_url`: only if phones must use another address than the TV does.

## Good to know
- Restarting the app ends the game and clears the scores. What has been asked is remembered, so questions do not come back until the rest have been used.
- Questions are in `quiz.json` (each with two source links), word puzzles in `puzzles.json`.
- The TV screensaver (5 minutes without the remote) shows the game again while phones are connected. The TV app still closes after 2 hours without a remote press, so press any button now and then.
- A guest network that is cut off from the home network cannot reach the games.
