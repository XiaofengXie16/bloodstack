package main

import (
	"slices"
	"testing"
)

func TestPlan(t *testing.T) {
	const header = "# syntax=docker/dockerfile:1\n"
	cases := []struct {
		name, input string
		want        []string
	}{
		{"multi-stage", header + "ARG V=22\nFROM node:${V}-alpine AS build\nRUN npm ci\nFROM nginx\nCOPY --from=build /out /site", []string{"docker.io/library/nginx:latest", "docker.io/library/node:22-alpine"}},
		{"unused stage", header + "FROM ruby AS unused\nFROM alpine", []string{"docker.io/library/alpine:latest"}},
		{"scratch", header + "FROM scratch", nil},
		{"alias inheritance", header + "FROM alpine AS base\nFROM base", []string{"docker.io/library/alpine:latest"}},
		{"no external frontend", "FROM alpine", nil},
		{"custom syntax", "# syntax=other/frontend:1\nFROM alpine", nil},
		{"external registry", header + "FROM registry.example.org/library/thing:1", nil},
		{"platform", header + "FROM --platform=linux/amd64 node", nil},
		{"missing arg", header + "ARG SOURCE\nFROM $SOURCE", nil},
		{"unknown variable", header + "FROM $UNKNOWN", nil},
		{"malformed", header + "FROM", nil},
		{"too many stages", header + "FROM alpine AS a\nFROM busybox AS b\nFROM nginx\nCOPY --from=a /test /test\nCOPY --from=b /foo /foo", nil},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			if got := candidates([]byte(c.input)); !slices.Equal(got, c.want) {
				t.Fatalf("got %v want %v", got, c.want)
			}
		})
	}
}
