# AI assistant in the Flutter app

The assistant is built, in `CredVert/lib/features/assistant`. This page covers how to run it, how it is wired, and what to check on a real phone. The API is in [AI_ASSISTANT.md](AI_ASSISTANT.md#api).

## Run it on an Android phone

The live server does not have the assistant yet, and the app hides the assistant when the server lacks it. To test before going live, use the backend on your computer.

1. Install [Android Studio](https://developer.android.com/studio) and open it once, so it installs the Android SDK. Then accept the licences:
   ```bash
   flutter doctor --android-licenses
   ```
2. On the phone, turn on **Developer options → USB debugging** and connect it with a cable.
3. In the project folder, start the backend:
   ```bash
   ./start.sh
   ```
4. In a second terminal, let the phone reach it and run the app:
   ```bash
   adb reverse tcp:8000 tcp:8000
   cd CredVert
   flutter run --dart-define=API_BASE_URL=http://localhost:8000/api/v1
   ```

`adb` is in `~/Android/Sdk/platform-tools`. Run the `adb reverse` line again whenever the cable is reconnected. This backend has its own accounts, so create a new one in the app.

No phone? `flutter run -d chrome --dart-define=API_BASE_URL=http://localhost:8000/api/v1` runs the same app in Chrome. There, answers arrive all at once and card pictures stay blank. Both are browser limits.

## How it is wired

| File | Job |
| :--- | :--- |
| `core/network/server_events.dart`, `ApiClient.postStream` | Reads the stream, with token refresh and readable errors |
| `core/utils/message_sanitizer.dart` | Removes card numbers, CVV, and expiry **before** a message leaves the phone |
| `assistant/domain/entities/chat.dart` | Immutable messages, cards, and proposed changes |
| `assistant/data/` | JSON and API calls |
| `assistant/presentation/providers/assistant_provider.dart` | The open chat, history, and proposed changes |
| `assistant/presentation/screens/assistant_screen.dart` | The screen |
| `assistant/presentation/widgets/ask_entry.dart` | The ways in: home, card page, wallet |

| When | What happens |
| :--- | :--- |
| A card is added or changed by chat | The wallet reloads, so home, wallet, and insights update at once |
| A card is removed by chat | Its number, CVV, and expiry are also erased from the phone's vault |
| A card is added by chat | The app offers to keep its full number in the vault. The chat never takes it. |
| A card is saved for later by chat | The shortlist reloads |
| A guest asks to add a card | The app opens sign-in, then returns to the chat and continues |
| Someone signs out | The chat, history, and permission to share card names are cleared |
| A banner points to `/assistant` | The assistant opens |

The feature follows the rules in `AGENTS.md`: no `setState`, stateless screens, and design tokens only.

## Fixed in the app along the way

* The wallet ignored a due day set on the server for cards already on the phone.
* There was no way to edit the due day. It is now next to the statement day, and both allow 1 to 31.
* "Next due" counted hours, not days, so it was often one day short.

## Check on a real phone

- [ ] An answer streams in, and Stop keeps the text
- [ ] The keyboard does not cover the message box
- [ ] "Add my card", confirm, and see it in the wallet
- [ ] "Keep its full number on this phone" opens the vault form with fingerprint
- [ ] "When is my next payment due?" matches the home screen
- [ ] Remove a card by chat, and see it gone from the wallet
- [ ] Airplane mode mid-answer shows a clear message and Try again
- [ ] Dark theme, large text, and TalkBack

## Before a release

* Deploy the backend first: migration, index, and key. See [Setup](AI_ASSISTANT.md#setup).
* Update the privacy policy and the Play Store and App Store data forms. Chat text is a new kind of data, and it is shared with an AI provider.
* Consider Gemini's paid tier. On the free tier, people at Google may read the questions.
