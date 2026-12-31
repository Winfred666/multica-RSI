package sopfailure

import (
	"encoding/json"
	"regexp"
	"strings"
)

type Report struct {
	State   string `json:"state,omitempty"`
	Action  string `json:"action,omitempty"`
	Source  string `json:"source,omitempty"`
	Message string `json:"public_message,omitempty"`
}

const prefix = "SoP failure: "

func (r Report) Encode() string {
	payload, _ := json.Marshal(r)
	return prefix + string(payload)
}

var (
	node     = regexp.MustCompile(`^[a-z][a-z0-9_-]*$`)
	location = regexp.MustCompile(`^https://github\.com/[\w.-]+/[\w.-]+/blob/[0-9a-f]{40}/(?:[\w.%~-]+/)*([\w.-]+\.py)#L([1-9][0-9]*)$`)
)

func Comment(raw string) string {
	const fallback = "SoP command failed."
	switch raw {
	case "daemon restarted while task was in flight", "task timed out", "runtime unavailable while task was queued",
		"task could not be delivered to its runtime", "runtime did not reconnect within the configured grace period":
		return raw
	}
	data, ok := strings.CutPrefix(raw, prefix)
	var r Report
	if !ok || json.Unmarshal([]byte(data), &r) != nil {
		return fallback
	}
	var fields []string
	for _, name := range []string{r.State, r.Action} {
		if node.MatchString(name) {
			fields = append(fields, "`"+name+"`")
		}
	}
	if match := location.FindStringSubmatch(r.Source); match != nil {
		fields = append(fields, "["+match[1]+":"+match[2]+"]("+r.Source+")")
	}
	message, _, _ := strings.Cut(r.Message, "\n")
	message = strings.TrimSpace(message)
	if message == "" || strings.ContainsRune(message, '\r') {
		message = fallback
	}
	if len(fields) == 0 {
		return message
	}
	return strings.Join(fields, " · ") + "  \n" + message
}
