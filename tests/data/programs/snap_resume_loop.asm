// snap_resume_loop: a snapshot taken in a wait loop (packet-truth D5). `start` (an entry given
// with the snapshot) calls `run`, whose loop waits on `$dc01`; the snapshot's PC is the `beq` of
// that loop (`wait_beq`), with X = $00 where `start` brings $14. `lone` is a loop nothing else
// reaches, for a snapshot taken there.
BasicUpstart2(start)
start:  ldx #$14
        jsr run
        stx $d020
        jmp start
run:    lda #0
        sta $d021
wait:   lda $dc01
wait_beq:
        beq wait
        rts
lone:   lda $dc01
lone_beq:
        beq lone
        jmp lone
