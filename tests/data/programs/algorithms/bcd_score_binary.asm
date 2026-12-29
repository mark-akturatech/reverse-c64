// Near miss: KB snippet maths/score-addition-in-decimal-mode with only its `sed` and `cld`
// removed (a binary add over the same chain), converted to KickAssembler. Harness as
// bcd_score.asm.
BasicUpstart2(start)
start:  jsr addscore
        rts
addscore:
clc
lda #$50	//50 points scored
adc score1	//ones and tens
sta score1
lda score2	//hundreds and thousands
adc #00
sta score2
lda score3	//ten-thousands and hundred-thousands
adc #00
sta score3
rts
score1: .byte 0
score2: .byte 0
score3: .byte 0
