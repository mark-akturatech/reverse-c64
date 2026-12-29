// snapshot: a store through a pointer that counts up for ever reaches the CPU port with an
// unknown value, so the banking is unknown from there on. The code under BASIC is possible
// program (inferred), and the stale RAM word at $FFFE (the KERNAL is in at the snapshot) is a
// possible IRQ vector, never a proven one: `table` stays data
* = $8000
start:  ldy #0
fill:   lda $dc04         // a timer: any value
        sta ($fb),y
        inc $fb
        bne fill
        inc $fc
        jsr under
        jmp fill
* = $9000
table:  .byte $a9, $01, $8d, $20, $d0, $60
* = $a000
under:  lda #2
        sta $d020
        rts
* = $fffe
        .word table
