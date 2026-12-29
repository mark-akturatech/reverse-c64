// trace: a BIT skip (both decodes are code) and a call that does not return, whose fall
// through decodes over the start of the code that really runs next (the stack pointer goes
// through an addition the walk's stack model does not follow, so statically the call returns)
BasicUpstart2(start)
start:  lda $dc01
        lsr
        bcc two
        lda #$01
skip:   .byte $2c          // BIT $02A9: steps over the instruction at `two`
two:    lda #$02
        sta $d020
        jsr noret
junk:   .byte $a9          // never run: with the next byte it reads as LDA #$A2
real:   ldx #$00
        stx $d021
        rts
noret:  tsx
        clc
        txa
        adc #2
        tax
        txs
        jmp real
