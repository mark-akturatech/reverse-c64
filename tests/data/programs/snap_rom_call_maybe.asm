// snapshot: a store through a pointer that counts up for ever reaches the CPU port, so the
// banking is unknown after it. `JSR $FFE1` (the KERNAL's STOP) may then run the ROM or the RAM
// beneath, where the bytes read `LDA #$63 / RTS`. A after the call is not $63: the ROM returns
// something else
* = $8000
start:  ldy #0
fill:   lda $dc04         // a timer: any value
        sta ($fb),y
        inc $fb
        bne fill
        inc $fc
        jsr $ffe1
show:   sta $0400
        jmp fill
* = $ffe1
under:  lda #$63
        rts
