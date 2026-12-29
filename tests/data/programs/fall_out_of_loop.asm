// Three routines without an RTS between them, each called: `init` runs into `draw`, and `draw`
// into `play` when its loop's last branch is not taken.
BasicUpstart2(start)
start:
    jsr init
loop:
    jsr draw
after:
    jsr play
    jmp loop
init:
    lda #0
    sta $fb
draw:
    ldx #7
dloop:
    lda #$20
    sta $0400,x
    dex
    bpl dloop
play:
    inc $d020
    rts
