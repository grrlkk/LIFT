# LIFT repository instructions

- Read README.md for architecture, setup and the limits of paper reproduction.
- LIFT is Coordinator + Feedback + shared state. The student simulator is an evaluation tool.
- Keep prompts and bundled compatibility utilities in writing_feedback/. Do not depend on a sibling Feak_next checkout.
- Keep student corpora, model weights, keys, local configs and runs out of Git. The requested paper PDF is tracked in paper/LIFT.pdf.
- Preserve historical run files and manifests; do not rewrite research evidence when relocating code.
- Use offline tests and the fixture demo for packaging checks. Do not launch paid model runs for repository maintenance.
- Use topic branches and Pull Requests for changes after the initial repository import.
