// run profile: letters printed through CHROUT in a loop (the KERNAL's interrupt comes while
// the ROM prints); fire on port 2 jumps into memory nothing loaded
BasicUpstart2(start)
start:  lda #$41
        jsr $ffd2
loop:   lda $dc00
        and #$10
        beq fire
        lda #$42
        jsr $ffd2
        jmp loop
fire:   jmp $c000
