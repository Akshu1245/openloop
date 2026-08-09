# Evolution example

This example demonstrates the policy without requiring a model API.

1. Complete an OpenLoop run that passes deterministic verification.
2. Inspect what it learned:

   ```bash
   loop evolve propose <run-id>
   loop evolve list
   ```

3. Evaluate the same task set with and without the candidate. Save the raw result under your
   repository, for example `reports/evals/evo_123.json`.
4. Record the comparison:

   ```bash
   loop evolve evaluate <candidate-id> \
     --baseline-passed 7 --baseline-total 10 \
     --candidate-passed 9 --candidate-total 10 \
     --regressions 0 \
     --evidence reports/evals/evo_123.json
   ```

5. `loop evolve show <candidate-id>` must say `benchmark_gate_passed: true` before promotion.
6. Promote with `loop evolve promote <candidate-id>`.
7. If later evidence shows a regression, use `loop evolve rollback <candidate-id>`.

The example deliberately separates **generating an idea** from **earning activation**.
