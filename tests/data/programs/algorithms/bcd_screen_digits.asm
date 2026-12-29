// KB snippet text-output/decimal-score-held-as-screen-characters, converted to KickAssembler
// (lower case, label colons). Harness: a call.
BasicUpstart2(start)
start:  jsr SCORE
        rts
SCORE:   inc $077c
         ldx #$05
SC:      lda $0777,x
         cmp #$3a
         bne SC2
         lda #$30
         sta $0777,x
         inc $0776,x
SC2:     dex
         bne SC
         rts
