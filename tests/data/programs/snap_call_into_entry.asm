// state_propagation: `main` (an entry) ends with `jsr sub`, whose call returns into `ret`, the
// entry the snapshot's stack names. `ret` is entered both ways: from the snapshot (`$D028` as
// saved, `$00`) and from `main`'s call (`$D028 = $05`); its state must hold both.
* = $01f7
        .byte <(ret - 1), >(ret - 1)    // pushed by the jsr at main
* = $4000
start:
main:   lda #$05
        sta $d028
        jsr sub
ret:    inc $d020
        jmp main
sub:    nop
inside: lda #1
        sta $d021
        rts
