# Long findings of `kankan doctor` continue on the next row — functional specification (not implemented)

`kankan doctor` prints rows of at most 120 characters: the text of a longer finding continues on the next rows, aligned under its column.

Changes [operations F§4](workflowops_spec_functional.md#4-kankan-doctor) and [doctor-output F§2](doctor-output_spec_functional.md#2-what-the-user-sees) item 1, where each finding is one line. The technical side is in the [technical specification](doctor-width_spec_technical.md).

## 1. Problem

A finding has three columns: its outcome, its name and its text. The text can be long: the `suite-warden` finding takes about 240 characters. The terminal then breaks it anywhere, also inside a word, and continues it under the first column, so the columns can no longer be read at a glance.

## 2. What the user sees

1. **A row has at most 120 characters**, counting the first two columns. A finding that fits is printed on one row, as before.
2. **A longer text continues on the next rows**, each starting under the beginning of the third column:

   ```
     ok       suite-warden           suite warden: on (default), turn folder `/data/exchange/kankan-shared/suitewarden`
                                     (set in `kankan.tune/config.local.properties`), longest turn 2 hours. It takes turns
                                     with the projects that use the same folder.
   ```

3. **Words are never cut.** A row ends only where the text has a space, so a path, an option or a word with hyphens stays whole.
4. **A word too long for a row** is printed whole and is the only case in which a row exceeds 120 characters. The first word of the text always stays beside the finding's name.
5. **A name longer than its column** (for example `properties:config.local.properties`) pushes the text of its first row to the right, as before. The next rows start under the third column like those of any other finding.
6. **A line break inside a text**, as some error messages have, counts as a space.

The width is always 120 characters, whatever the width of the terminal, also when the output goes to a file or another program.

## 3. What does not change

- The wording, the order and the moment in which findings appear, the exit status, and where the output goes.
- The entries under "Manual steps:" and "Suggestions:", which have no columns: each stays on one line, so that a command in it can be copied.
- The JSON result: its texts have no added line breaks.

## 4. Acceptance tests

1. The `suite-warden` finding of [§2](#2-what-the-user-sees) is printed exactly as shown there.
2. A finding whose row has exactly 120 characters is printed on one row; with one more character, its last word goes to the next row.
3. A text with a path of 100 characters in the middle: the path is whole, alone on its row, and the text after it continues on the next row. When the path is the first word, it is beside the name.
4. A text in which a word with hyphens crosses the limit: the whole word goes to the next row.
5. A finding with a name longer than its column and a long text: the first row has at most 120 characters and the next ones start under the third column.
6. A manual step and a suggestion longer than 120 characters are each printed on one line.
7. Asked for JSON, the result for a long finding is the same as before.

## 5. Out of scope

- Adapting to the width of the terminal, and a setting for the width.
- The output of other commands, such as `kankan status` and `kankan reconcile`.

## 6. Decisions

| Decision | Asked by |
|---|---|
| Rows of at most 120 characters, whole words, continuation under the third column | user (card description) |
| Only the third column is wrapped, not the manual steps and suggestions: the card names the third column | analyst, 2026-12-24 |
| The same width in a file or a pipe: the output does not depend on where it goes | analyst, 2026-12-24 |
