# Filing new documents

Every new document in the inbox gets a suggestion for where it belongs. **Nothing moves until you confirm.**

## What you see and what you can do

The inbox shows each new document once, under a tab with the folder it would go into, for example `Privat › Versicherungen › Kfz` *(new folder)*. Your todos are always beside it.

- **Confirm** files a document, creates the folder if it is new, and marks the document done. **Confirm these 3** does it for a whole tab, **Confirm all** for every document that has a folder.
- **Todo** files it too, but keeps it among your todos.
- Click the name of a new folder to change it before confirming.
- **⋯ → Another folder…** picks an existing folder instead. **⋯ → Done, leave it …** takes the document out of the inbox without moving it.
- **Undo** in the message puts the documents back into the inbox with their suggestion. A folder created for them stays.

Documents nothing fitted are under **No folder yet**, and those that could not be read are at the top. **Review one by one** shows each document with its data. The suggested folder is already chosen there.

The switches are in **Settings → Filing**: folder suggestions as a whole, new folders, year folders, and your own rules.

## How a suggestion comes about

1. **Documents that arrive together are planned together.** Once a document is processed, the plan waits while documents uploaded within ten minutes of it are still being processed, for up to twenty minutes. A scanner batch or a multi-file upload is then grouped in one pass: the same sender and type, similar titles. So three bank statements get one folder, not three.
2. **Open suggestions count as folders.** A suggestion you have not decided on yet is a *proposed* folder. A document arriving later matches it like a real folder, and the AI model sees it marked as proposed. A later letter from the car insurer therefore joins `Versicherungen/Kfz` instead of starting `Autoversicherung`. Approving one of them creates the folder; the others then simply go into it.
3. **Second chances.** A document nothing fitted is planned again with the next new documents, so two of a kind can form a folder together.

Where a group goes, strongest evidence first:

- **Your own rules** (Settings → Filing). For example, "Stadtwerke nach Wohnung/Nebenkosten".
- **How you filed such documents before.** Each document is compared with the filed ones by sender, type and title. If a clear majority of those close to it lie in one folder, it goes there, without asking the AI model.
- **The AI model**, when one is set up (Settings → Processing). It gets one question per document, or per group of nearly identical ones: which of these folders? It sees each folder with examples of what is in it and can only answer with a folder from the list, "a new folder" or "none". A new folder is named in a second question. If the model cannot be reached, documents wait for it for up to two hours before the next rule decides.
- **Without a model**, folders are matched and named from the titles. A new folder then needs at least two documents.

Year folders follow the target's habit. If the target already has `2025` and `2026`, a document goes into its year. 
A document you uploaded into a folder only goes deeper below that folder. A document without a folder, or one only in the folder a scanner puts everything into, may go anywhere.

The reasons shown with a suggestion can quote title words, so they are stored encrypted like the titles.


## Type and tags

What you correct on a document also counts for the next one like it: if you changed the type or tags of earlier letters from the same sender with a similar title, DocNest uses your version instead of the AI model's.

## Measuring the quality

`tests/test_filing_quality.py` files three invented households with a real model and prints what went where. It is skipped unless `DOCNEST_QUALITY_MODEL` names an Ollama model.
