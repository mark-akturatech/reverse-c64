// Places the KB names: the CPU port, a vector's two bytes, ROM entries called at their start and past
// it, and timer latches.
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        ldy #0
        sty $dd05
        lda #$fe
        sta $dd04
        lda #0
        sta $dc03
        lda #7
        sta $d020
        lda #$37
        sta $01
        cli
        jsr $e453
        jsr $a660
        jsr $a68e
        jsr clear
        jmp $a7ae
clear:  lda #0
first:  sta $d000
second: sta $d002
        bit count
        bne other
        lda #0
other:  sta $d004               // (two values meet here)
        rts
irq:    inc count
        jmp $ea31
count:  .byte 0
