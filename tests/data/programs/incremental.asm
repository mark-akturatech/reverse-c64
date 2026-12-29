// incremental propagation: `outer` patches its own JSR to `worker`, which the walk reaches only
// in round 2 (the patched target resolves in round 1). In round 2 `outer` and its caller `start`
// are recomputed (outer's call target and then its summary changed); `steady` is not
BasicUpstart2(start)
start:  jsr steady
        jsr outer
        rts
steady: lda #1
        sta $0400
        rts
outer:  lda #<worker
        sta call+1
        lda #>worker
        sta call+2
call:   jsr $0000
        rts
worker: lda #0
        sta $0401
        rts
