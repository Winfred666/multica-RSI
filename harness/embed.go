// Package harness ships the workspace startup kit with the server.
package harness

import "embed"

//go:embed startup.gotmpl
var StartupPrompt string

//go:embed manifest.json skills
var Files embed.FS
