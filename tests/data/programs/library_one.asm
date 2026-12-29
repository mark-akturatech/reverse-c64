// routine-library: the first of two programs that share routines. `print` copies a message to
// the screen, `score` adds to a BCD score and shows it, `volume` sets the SID volume, `tiny` is
// three instructions. library_two holds the same `print` at another address, `score` with one
// store more, `volume` with one constant changed and the same `tiny`.
BasicUpstart2(start)
start:  jsr print
        jsr score
        jsr volume
        jsr tiny
loop:   jmp loop
print:  ldx #0
!:      lda msg,x
        beq !+
        sta $0400,x
        inx
        bne !-
!:      rts
score:  sed
        clc
        lda total
        adc #$10
        sta total
        lda total+1
        adc #0
        sta total+1
        cld
        lda total
        and #$0f
        ora #$30
        sta $0401
        lda total
        lsr
        lsr
        lsr
        lsr
        ora #$30
        sta $0400
        rts
volume: lda #$0f
        sta $d418
        lda #$01
        sta $d404
        ldx #0
        stx $d405
        rts
tiny:   lda #0
        sta $d020
        rts
msg:    .text "HELLO"
        .byte 0
total:  .word 0
