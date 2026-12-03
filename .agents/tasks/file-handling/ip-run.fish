#!/usr/bin/env fish
# usage: ip-run.fish <pytest args...>   (runs in the worktree backend with the test env)
source '/home/imyuvi/projects/mokinjay project/mokinjay project/.agents/tasks/file-handling/test-env.fish'
cd '/home/imyuvi/projects/mokinjay project/mokinjay project/.worktrees/file-handling/backend'
./venv/bin/python -m pytest $argv
