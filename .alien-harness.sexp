;; Workspace defaults for alien-harness on aikit-pele-harness.
;; Untrusted workspace config can only tighten (never escalate) security policies.
((model "gemini-2.5-pro")
 (prompt-cache t)
 (max-turns 24)
 (skills-dirs (".alien-harness/skills" ".agents/skills")))
