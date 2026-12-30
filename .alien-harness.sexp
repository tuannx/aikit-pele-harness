;; Workspace defaults for alien-harness on aikit-pele-harness (DeepSeek API default).
;; Untrusted workspace config can only tighten (never escalate) security policies.
((model "deepseek-chat")
 (prompt-cache t)
 (max-turns 24)
 (skills-dirs (".alien-harness/skills" ".agents/skills")))
