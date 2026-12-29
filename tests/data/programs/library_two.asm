// routine-library: the second program (see library_one). The same `print` at another address
// with another message and screen row, `score` with one store more (the high digit also to the
// border), `volume` with one constant changed, the same `tiny`, and `other`, found in neither.
BasicUpstart2(start)
start:  jsr other
        jsr tiny
        jsr volume
        jsr score
        jsr print
loop:   jmp loop
other:  ldy #7
!:      lda #1
        sta $d800,y
        dey
        bpl !-
        rts
tiny:   lda #0
        sta $d020
        rts
volume: lda #$0e
        sta $d418
        lda #$01
        sta $d404
        ldx #0
        stx $d405
        rts
score:  sed
        clc
        lda points
        adc #$10
        sta points
        lda points+1
        adc #0
        sta points+1
        cld
        lda points
        and #$0f
        ora #$30
        sta $0429
        lda points
        lsr
        lsr
        lsr
        lsr
        ora #$30
        sta $0428
        sta $d020
        rts
print:  ldx #0
!:      lda text,x
        beq !+
        sta $0428,x
        inx
        bne !-
!:      rts
text:   .text "WORLD"
        .byte 0
points: .word 0
