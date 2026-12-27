"""Fix #321: docker.sock bulunamadi imzasi needs_docker_socket olur (hrishikeshdkakkad/fluidbox). Ag/surec yok."""
from tools.trials.classify import classify_log, superclass


def test_socket_not_found_is_needs_docker_socket():
    lines = ['{"level":"error","msg":"BOOT FAILED","error":"Socket not found: /var/run/docker.sock"}',
             "Error: Socket not found: /var/run/docker.sock", "[ERROR] Application process exited unexpectedly (Exit code: 1)."]
    assert classify_log(lines, "start") == "needs_docker_socket"
    assert superclass("needs_docker_socket") == "arac_siniri"


def test_other_missing_socket_unchanged():
    assert classify_log(["Error: Socket not found: /tmp/app.sock"], "start") == "start_unknown"
    assert classify_log(["connect: no such file /var/run/docker.sock.bak"], "start") == "start_unknown"
