// Emit a read-only image fetch graph. The real frontend always gets the original Dockerfile.
package main

import (
	"bytes"
	"context"
	"fmt"
	"os"
	"regexp"
	"strings"

	"github.com/distribution/reference"
	"github.com/moby/buildkit/client/llb"
	"github.com/moby/buildkit/frontend/dockerfile/instructions"
	"github.com/moby/buildkit/frontend/dockerfile/parser"
	"github.com/moby/buildkit/frontend/dockerfile/shell"
	ocispec "github.com/opencontainers/image-spec/specs-go/v1"
)

var frontend = regexp.MustCompile(`^(docker.io/)?docker/dockerfile:1(\.[0-9]+)*$`)
var literal = regexp.MustCompile(`^[a-zA-Z0-9_.-]+$`)

func candidates(src []byte) []string {
	syntax, _, _, ok := parser.DetectSyntax(src)
	if !ok || !frontend.MatchString(syntax) {
		return nil
	}
	parsed, err := parser.Parse(bytes.NewReader(src))
	if err != nil {
		return nil
	}
	stages, args, err := instructions.Parse(parsed.AST, nil)
	if err != nil || len(stages) == 0 {
		return nil
	}
	var env []string
	for _, a := range args {
		for _, v := range a.Args {
			if v.Value == nil || !literal.MatchString(*v.Value) || strings.HasPrefix(v.Key, "BUILD") || strings.HasPrefix(v.Key, "TARGET") {
				return nil
			}
			env = append(env, v.Key+"="+*v.Value)
		}
	}
	aliases := map[string]int{}
	for i, s := range stages {
		if s.Name != "" {
			aliases[strings.ToLower(s.Name)] = i
		}
	}
	needed := map[int]bool{len(stages) - 1: true}
	var names []string
	for i := len(stages) - 1; i >= 0; i-- {
		s := stages[i]
		if !needed[i] {
			continue
		}
		for _, cmd := range s.Commands {
			if c, ok := cmd.(*instructions.CopyCommand); ok && c.From != "" {
				if j, yes := aliases[strings.ToLower(c.From)]; yes && j < i {
					needed[j] = true
				}
			}
		}
		if j, yes := aliases[strings.ToLower(s.BaseName)]; yes && j < i {
			needed[j] = true
			continue
		}
		if s.Platform != "" || s.BaseName == "scratch" {
			continue
		}
		lex := shell.NewLex(parsed.EscapeToken)
		lex.SkipUnsetEnv = true
		name, _, err := lex.ProcessWord(s.BaseName, shell.EnvsFromSlice(env))
		if err != nil || strings.Contains(name, "$") {
			continue
		}
		ref, err := reference.ParseNormalizedNamed(name)
		if err != nil || reference.Domain(ref) != "docker.io" {
			continue
		}
		names = append(names, reference.TagNameOnly(ref).String())
	}
	if len(names) > 2 {
		return nil
	}
	return names
}

func main() {
	src, err := os.ReadFile(os.Args[1])
	if err != nil {
		os.Exit(1)
	}
	var states []llb.State
	for _, name := range candidates(src) {
		fmt.Fprintln(os.Stderr, "Speculative base", name)
		// A file op requires the image snapshot without executing ONBUILD or any process.
		states = append(states, llb.Image(name).File(llb.Mkdir("/.bs-probe", 0755)))
	}
	if len(states) == 0 {
		return
	}
	d, err := llb.Merge(states).Marshal(context.Background(), llb.Platform(ocispec.Platform{OS: "linux", Architecture: "arm64"}))
	if err != nil || llb.WriteTo(d, os.Stdout) != nil {
		os.Exit(1)
	}
}
