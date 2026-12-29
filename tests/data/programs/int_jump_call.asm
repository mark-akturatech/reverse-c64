// idioms: a script interpreter with a jump command (two fetched bytes into the pointer), a
// call command (the pointer saved first) and a return command (the pointer loaded back)
BasicUpstart2(start)
.label p = $fb
start:  lda #<script
        sta p
        lda #>script
        sta p+1
run:    jsr fetch
        cmp #1
        beq jump
        cmp #2
        beq call
        cmp #3
        beq ret
        cmp #4
        beq show
        rts
jump:   jsr fetch
        pha
        jsr fetch
        sta p+1
        pla
        sta p
        jmp run
call:   jsr fetch
        tax
        jsr fetch
        tay
        lda p
        sta save
        lda p+1
        sta save+1
        stx p
        sty p+1
        jmp run
ret:    lda save
        sta p
        lda save+1
        sta p+1
        jmp run
show:   jsr fetch
        sta $d020
        jmp run
fetch:  ldy #0
        lda (p),y
        inc p
        bne f1
        inc p+1
f1:     rts
save:   .word 0
script: .byte 4, 1, 2, <sub, >sub, 1, <tail, >tail
        .fill 16, $ee
tail:   .byte 4, 2, 0
sub:    .byte 4, 7, 3
