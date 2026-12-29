// KB snippet maths/score-addition-in-decimal-mode, converted to KickAssembler (a routine
// label, an `rts` after it). Harness: the score cells and a call.
BasicUpstart2(start)
start:  jsr addscore
        rts
addscore:
sed		//set decimal mode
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
cld		//clear decimal mode
rts
score1: .byte 0
score2: .byte 0
score3: .byte 0
