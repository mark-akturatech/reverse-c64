// A routine whose last instruction is a branch that is always taken, into another routine: that
// routine's return is its own.
BasicUpstart2(start)
start:
    sei
    lda #5
    jsr show
    jsr say
after:
    lda #7
    sta $d021
main:
    jmp main
say:
    lda #2
    bne show
    .byte $02               // (not code)
show:
    sta $d020
    rts
