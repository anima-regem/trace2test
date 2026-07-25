# AI Assistance Disclosure

This project was built for the SigNoz "Agents of SigNoz" hackathon with substantial
AI assistance, disclosed here per the hackathon rules.

## What AI was used for

- **Code generation**: the majority of application code (demo services, control plane,
  compiler, simulator, CLI, UI) was drafted by an AI pair programmer (Cascade, powered by
  Anthropic Claude) working from a human-authored product plan.
- **Planning**: the product concept, scope cuts, and architecture were developed
  iteratively between the human author and the AI assistant.
- **Documentation**: README, architecture notes, and the demo script were AI-drafted
  and human-edited.

## What humans did

- Product direction, scope decisions, and all final calls.
- Review, testing, and verification of the golden path end-to-end.
- SigNoz configuration validation, demo recording, and the project blog.

## What AI did NOT do

- No AI-generated content was submitted unreviewed.
- No proprietary or third-party code was copied; dependencies are declared in
  `pyproject.toml` and `ui/package.json`.

The demo agent in `apps/agent_gateway` calls OpenAI (`gpt-4o-mini`) at runtime; recorded
replays are served from local fixtures and never leave the machine.
