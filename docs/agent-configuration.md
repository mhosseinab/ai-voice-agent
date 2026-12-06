# Business documents, prompt and language

Open **Configuration → Business & agent** and sign in with operator access.

1. Enter your business name.
2. Choose **فارسی — Farsi** or **English** for both the voice and business agent.
3. Upload UTF-8 `.txt`, `.md` or `.json` files, or select **Paste a document** and paste the text. PDF and Word files require copying their text into the editor. Edit titles/content or remove individual documents before saving.
4. Edit **System prompt → Conversation instructions** to set the role, tone and response style. **Reset prompt** restores the application default in the editor; save to apply it.
5. Select **Save agent settings**, then start a new conversation. No server restart is needed.

End the current conversation before editing. The server also rejects saves while a conversation is active, including one opened in another browser. A stale revision cannot overwrite a newer save; reload saved settings before trying again. Unsaved changes remain drafts until saved and are discarded when leaving the panel.

The pilot accepts up to eight documents totaling 10,000 characters, plus a 3,000-character prompt. Uploads are read as plain text, never executed or rendered as HTML. The documents are supplied together as bounded model context; this is not a vector index or an automatic website crawler.

Saved panel documents **replace** the server business-file facts, so real business knowledge cannot accidentally inherit fictional Northstar pricing or policies. Removing every panel document restores `VOICE_BUSINESS_PATH`, whose supplied default remains clearly labeled sample data. Enter the correct business name when supplying documents. JSON uploads are treated as document text; they do not have to follow the starter business-file schema.

The editable prompt controls conversation preferences in both GPT-Live and the PydanticAI backend. Application business-tool/delegation rules, exact callback playback and confirmation requirements, and the selected language remain mandatory. Farsi uses GPT-Live; the configured Qwen streaming comparison remains English-only. Switching language also selects the matching language for tracked Qwen callback readbacks.

The authenticated `GET /configuration` and `POST /configuration` routes read/save these settings atomically in the existing local SQLite database. Saved values override startup defaults after restart. Each session records the configuration revision, business identity, document titles and sample-data flag. The normal business-tool ledger can contain document contents when an overview is read; exports retain that normal evidence. Full overview snapshots are excluded from repeated completed-tool history to avoid multiplying context on later turns. Configuration responses use `Cache-Control: no-store`; credentials are never included.
