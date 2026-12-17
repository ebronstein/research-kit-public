---
name: check_train_eval_match_and_read_outputs
description: "before a first launch, compare what the reward teaches with what the eval measures; before fixing a bad result, read 20 outputs"
metadata:
  type: feedback
---

Correct code and passing tests say nothing about whether an experiment can answer its question. A typical failure: the training
set has only one kind of answer (say, multiple-choice letters), the eval has others, and the model learns to force every answer into the
training format. The eval score drops, averages suggest a plausible but wrong cause, and time goes into fixing that.

1. **Before the first launch on a new dataset, eval or reward,** have someone who didn't build it compare training and eval
   data: answer types, prompt format, length, difficulty, overlap. Read 20 rows of each. Ask what a policy that maximizes this
   reward would do badly on the eval. Search for known problems with the dataset.
2. **Before building a fix for a bad result,** split the metric by problem attributes, read at least 20 failing outputs, write
   down two or more explanations, and run the cheapest test that separates them.
3. **Report surprising facts about data or setup,** even when they don't affect your own task. Keep them in a "Known
   limitations" list (`plan/PLAN.md`) and reread it when interpreting results.
4. **Review conclusions, not only code:** give a reviewer the claim and the raw outputs, and ask for the best competing
   explanation.
