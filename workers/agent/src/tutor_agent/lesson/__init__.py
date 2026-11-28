"""A lesson, compiled once and taught in beats.

``source``    a document becomes numbered paragraphs (deterministic).
``blueprint`` the compiled lesson and the rules it must satisfy.
``compiler``  paragraphs → blueprint with the model, validated and repaired.
``store``     compiled blueprints kept by source digest and compiler version.
``prompts``   what the tutor model is told: one stable system prompt, one card per beat.
``engine``    the code-owned teaching state machine the live session and the harness share.
"""
