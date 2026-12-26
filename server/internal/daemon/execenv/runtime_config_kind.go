package execenv

// The daemon isolates quick-create requests from execution-time context.
func (ctx TaskContextForEnv) isQuickCreate() bool {
	return ctx.ChatSessionID == "" && ctx.DocID == "" && ctx.QuickCreatePrompt != ""
}
