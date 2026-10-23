# Classroom demo guide (final presentation)

## Before class

1. Bring a wired speaker and plug it into the PC. Check that Windows sends sound to it (speaker icon on the taskbar).
2. Run `.\Start-Demo.ps1` and open http://localhost:5001. Wait for "F5-TTS is loaded" in the TTS window; the page should say "Server connected."
3. Ask one practice question so both models are warm. "Other method, for comparison" should show the embeddings' pick, not "model still loading."
4. Have the evaluation summary open (`eval\results\<latest>\summary.md`) and a short Spanish recording ready in case the microphone acts up.

## Five-minute walkthrough

1. **Full loop:** press **Record a question** and ask "What languages can you speak?" Point out the transcript, the matched question, the score and the voice.
2. **Sentence by sentence:** with **F5-TTS, sentence by sentence**, the status line says when Sky started speaking and when all sentences were done. Compare with **whole answer at once**.
3. **Matching by meaning:** type "Who developed you?". TF-IDF finds no shared words and says it doesn't know; the comparison row shows that embeddings pick "Who built you?". Restart with `.\Start-Demo.ps1 -Matcher embedding` if you want embeddings to answer.
4. **Spanish:** say or upload "¿Quién te creó?". Whisper sometimes mistranslates this short question; embeddings also compare the original Spanish, which can rescue it.
5. **Out of scope:** type "How much is tuition?". Sky says it doesn't know instead of guessing.
6. **Evaluation:** show the summary tables: word error rate by language, accuracy of both methods, the effect of noise, and the voice timings.

## Backups

- Microphone not working: upload the recording, or type the question.
- F5-TTS too slow or offline: use **Browser voice** and say it is the browser's voice, not the model.
- Web page problem: use the command line, `.\Run-CLI.ps1 -Text "What is Sky?"`.

## What to explain

Whisper turns speech into text and translates other languages to English. Two methods find the answer: TF-IDF (exact words, Week 6) and sentence embeddings (meaning, multilingual). The TTS server from Week 4 turns the answer into speech with F5-TTS, sentence by sentence so Sky starts talking sooner. The evaluation measures each step on recorded questions, with and without background noise. Current limits: a six-topic FAQ, English-only answers (the voice model has no Spanish training), and a small test set.
