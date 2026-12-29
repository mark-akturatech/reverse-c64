// A program whose page of instructions is its own: shown by its own code from its own data,
// in one file, nothing packed.
#import "lib.inc"
BasicUpstart2(start)
start:  sei
        ldx #$ff
        txs
        lda #0
        sta $d020
        sta $d021
page:   ClearScreen(1)
        Print(2, 10, how, 12)
        Print(5, 2, how1, 32)
        Print(22, 6, space, 23)
wait:   lda #$7f
        sta $dc00
        lda $dc01
        and #$10
        bne wait
play:   ClearScreen(5)
        Print(0, 10, score, 11)
        ldx #0
loop:   WaitFrame()
        lda path,x
        tay
        lda #$51
        sta $0540,y
        inx
        jmp loop
how:    .text "INSTRUCTIONS"
how1:   .text "MOVE THE STONES WITH JOYSTICK 2 "
space:  .text "PRESS SPACE TO BEGIN..."
score:  .text "SCORE 00000"
path:   .fill 256, mod(i * 13, 200)
