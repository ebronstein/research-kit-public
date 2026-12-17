---
name: research-writing
description: Write or edit research prose that busy collaborators can read. Covers progress reports, paper sections, experiment write-ups, results summaries, READMEs of findings, emails/Slack updates about results. Takeaways first, short sentences, numbers only where they carry a claim, calibrated (not hedged) language, no filler and no LLM tells. Includes a per-section checklist and before/after examples. Use whenever drafting or revising prose about research results for people other than the author, in LaTeX, Markdown or plain text.
---

# Research writing for busy readers

The reader is a smart collaborator who is not in the weeds. They will read the first sentence of each
section, the figure captions, and maybe one paragraph. Write so that is enough.

Two goals, from Nanda: **inform, don't persuade**, and **be precise, not impressive**. Every sentence
either states a finding, gives the evidence for one, or tells the reader how sure to be.

## 1. Before writing: decide the claims

- Write the 1–3 claims the piece makes, each as one plain sentence a collaborator could repeat
  ("Label smoothing improves calibration without changing accuracy").
  Everything else in the piece supports, qualifies or contextualises one of them. Cut what doesn't.
- For each claim, write its evidence and its strength (see §4). A claim without evidence is a
  hypothesis: call it one.
- Name the reader and what they already know. Define every project-specific term once, on first
  use, in plain words; then never vary it (pick "the filtered model", not "the filtered model / the clean run / our variant").

## 2. Structure: takeaways first

- **Lead with the answer.** The first sentence of a document, section and paragraph states its
  point. Context and method come after, for readers who want them.
- A summary/takeaways block is mostly words. Put in a number only if it would appear in an abstract
  ("4× less wall-clock to the same score"), never a table's worth.
- One paragraph, one point. A paragraph's first sentence is its topic sentence; if you can't write
  one, the paragraph has no point.
- Main text: only results that support a claim. Secondary results, every ablation, and
  implementation detail go in an appendix, with a one-line pointer from the main text.
- Caveats: state each one **once**, plainly, where it matters most (usually a short "How sure we
  are" paragraph), not as a hedge on every sentence.
- Figures: one message each. The caption's first sentence is the takeaway ("Method A matches the
  baseline in half the time"); then what is plotted, then how to read it (seeds, bands, hardware).

## 3. Sentences and words

- Short sentences: aim for 15–20 words, split anything over 30. One idea per sentence.
- Subject and verb early and close together; the actor named (active voice) unless the actor
  doesn't matter.
- Put the new or important information at the end of the sentence (the stress position), and
  old/linking information at the start (Gopen & Swan).
- Concrete over abstract: "answers grow from 200 to 500 tokens", not "length dynamics shift".
- Plain words: use, show, method, because, about; not leverage, demonstrate, methodology, due to
  the fact that, approximately.
- Positive form: say what is, not what isn't ("A trails the baseline by 0.02", not "A does not
  quite match the baseline").
- Cut throat-clearing: "It is worth noting that", "Importantly,", "In order to", "As we can see",
  "It should be mentioned".
- Write about the subject, not the document: "The filter drops 30% of examples", not "This
  section discusses the fraction of examples the filter drops".

## 4. Numbers and calibration

- A number earns its place only if a claim depends on it. Give it with its unit and its comparison
  ("+0.03 accuracy over the random control"), and with its uncertainty when that is known
  (seeds, SE, range).
- Round to what the evidence supports (0.71, not 0.7134, from one seed).
- One number per claim in prose; tables for the rest, in the appendix.
- Match the verb to the evidence. Strong: "shows", "is". Medium: "suggests", "is consistent with".
  Weak: "in one run", "a first look". Never "proves" for an empirical ML result. Say the evidence
  base in the sentence when it is thin ("with one seed, ...").
- Distinguish what was measured from what is inferred ("X fell while Y rose; we think Y causes X").
- No defensive hedging stacks ("may potentially suggest a possible"). One calibrated qualifier, or
  none plus an explicit caveat.

## 5. LLM tells to remove

Drafts written by language models share habits that cost the reader time. Remove them on sight:

- **Inflation**: "crucial", "pivotal", "robust", "comprehensive", "significant" (unless
  statistical), "delve", "landscape", "underscores", "highlights the importance of", "a testament to".
- **Staged contrasts**: "not just X but Y", "X isn't about A — it's about B", "rather than merely".
- **Forced triads**: lists of three that are there for rhythm ("faster, cheaper, and more robust").
- **Dramatic closers**: a one-line paragraph or fragment that restates the point ("The result is
  clear."). Summary sentences at the end of every paragraph.
- **Shallow -ing tails**: ", highlighting the potential of our method", ", underscoring the need for ...".
- **Transition filler** at sentence starts: Additionally, Furthermore, Moreover, Notably,
  Interestingly, Overall, In summary.
- **Dash chains**: em dashes as an all-purpose connector. Use a period, a colon or parentheses.
- **Bold as decoration** and bullet lists for connected reasoning (bullets are for real lists).
- **Vague attribution and scope**: "studies show", "it is widely believed", "various factors".
- **Chatbot residue**: "Let me know if...", "I hope this helps", "Here is a summary of...".
- **Dumped detail**: run IDs, config keys, file paths, and wall-of-numbers parentheticals in main
  text. They go in an appendix or a SOURCES file.

## 6. Per-section checklist (run on every section before calling it done)

Read the section once as the busy collaborator, then answer each item; fix and re-read until all pass.

1. **Point first.** Does the first sentence state the section's main takeaway? Could a reader stop
   there and know what we found?
2. **Claims.** Can I list the section's claims in ≤3 sentences? Is every paragraph tied to one?
3. **Evidence and strength.** Does each claim have its evidence next to it, and a verb that
   matches its strength (§4)? Is the evidence base (seeds, runs, hardware) stated where thin?
4. **Numbers.** Does every number carry a claim, have a unit and a comparison, and use sensible
   precision? Are there >2 numbers in a sentence or >5 in a paragraph? (If so, move them to a table.)
5. **Sentences.** Any sentence over 30 words? Any paragraph over ~6 sentences? Any passive voice
   hiding who did what?
6. **Terms.** Is every term defined at first use and used the same way throughout?
7. **LLM tells.** Search for the §5 words and patterns (dashes, "not just", "Additionally",
   "crucial", triads, closers). Remove each one unless it is the plainest way to say the thing.
8. **Caveats.** Is each caveat stated once, plainly? No hedging stacks?
9. **Figures.** Does each caption start with the takeaway? Is the figure referenced in the text by
   what it shows?
10. **Cut.** Delete one sentence. Did the section lose anything? If not, repeat.

For long documents, run items 1–4 on the outline (one line per section) before drafting.

## 7. Before/after examples (typical LLM report prose)

The experiments and numbers in these examples are made up; they show the form, not results to quote.

**Example 1: buried takeaway, number dump.**

> Before: In this section, we present a comprehensive analysis of the data filtering results. Across all settings, we
> observe a range of behaviors: filter-30 achieves an accuracy of 0.714 (vs. 0.691 for random-30 and 0.702 for the full
> data), with a loss of 1.213 and a calibration error of 0.041, while filter-50 reaches 0.698. Notably, these results
> highlight the crucial role of data quality.

> After: Dropping the lowest-quality 30% of the training data beats dropping a random 30%. The filtered model is more
> accurate than its random control on all five test sets, by 0.02 on average (one seed each).

What changed: the claim moved to the first sentence; one number with its comparison and evidence base replaced six;
"comprehensive", "Notably", "crucial", "highlight" are gone.

**Example 2: hedging stack and staged contrast.**

> Before: While preliminary, these findings may potentially suggest that a smaller batch is not just a way to save
> memory — it could also, in some settings, possibly improve final performance.

> After: A smaller batch saves memory; whether it also raises final accuracy is open. It ended 0.01 ahead, but two
> seeds of the same setup differ by as much. We are running three more seeds to find out.

What changed: one calibrated statement plus the evidence and the test that will settle it, in place of four qualifiers
and a "not just X — Y" contrast.

**Example 3: writing about the document, -ing tail, triad, closer.**

> Before: Figure 3 shows the evaluation accuracy over training time for the different methods, illustrating the
> efficiency, scalability, and robustness of our approach. Our method clearly outperforms the baseline. This
> underscores the promise of our method.

> After (as a caption): **The new schedule reaches the baseline's accuracy in about half the training time.** Test
> accuracy vs. training hours on the same GPU; lines are means of three seeds, bands show the range.

What changed: the caption opens with the takeaway; the triad, the "-ing" tail and the closer are gone; "clearly
outperforms" became a specific, checkable claim; the plot's reading instructions follow.

## 8. Workflow

1. Claims and outline (§1), one line per section; run checklist items 1–4 on it.
2. Draft fast, main text first, appendix after.
3. Edit section by section with the checklist (§6). For a long piece, have a subagent run the
   checklist on a section cold, without your context, and report failures.
4. Check every number against its source (keep a source map for reports that will be shared).
5. Read the rendered output (PDF pages as images, not only the source).

## Sources

Adapted, not copied; rule names follow the originals where they exist.
- N. Nanda, "Highly Opinionated Advice on How to Write ML Papers" (Alignment Forum, 2025):
  inform not persuade, precision not obfuscation, 1–3 claims, claim-strength calibration, captions.
  https://www.alignmentforum.org/posts/eJGptPbbFPZGLpjsp/
- G. Gopen & J. Swan, "The Science of Scientific Writing", American Scientist 78 (1990): stress and
  topic positions, subject–verb proximity.
- W. Strunk, *The Elements of Style* (composition rules: active voice, positive form, concrete
  language, omit needless words), as packaged in obra/the-elements-of-style
  (`writing-clearly-and-concisely` skill).
- Wikipedia, "Signs of AI writing" (WikiProject AI Cleanup) and the MIT-licensed humanizer skill
  (github.com/blader/humanizer) derived from it: the LLM-tell catalogue in §5.
- "The Elements of Agent Style" (github.com/yzhao062/agent-style, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); packaged as
  pchalasani/claude-code-tools `agent-style`): claim calibration, term consistency, transitions,
  summary closers, 30-word sentence limit.
- M. Mensh & K. Kording, "Ten simple rules for structuring papers", PLOS Comp. Biol. (2017):
  one message per paragraph and per figure, context–content–conclusion.
