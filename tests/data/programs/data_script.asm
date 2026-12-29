// render/languages: a script that is no music. $00 ends it, $01 jumps, $02 shows a colour, any
// other byte is a time to wait. Nothing in the code says what $02 is called: only a format does
BasicUpstart2(start)
.label p = $fb
start:  lda #<script
        sta p
        lda #>script
        sta p+1
frame:  jsr run
        jmp frame
run:    lda left
        beq cmd
        dec left
        rts
cmd:    jsr fetch
        cmp #0
        beq stop
        cmp #1
        beq jump
        cmp #2
        beq show
        sta left
        rts
stop:   rts
jump:   jsr fetch
        pha
        jsr fetch
        sta p+1
        pla
        sta p
        jmp cmd
show:   jsr fetch
        sta $d020
        jmp cmd
fetch:  ldy #0
        lda (p),y
        inc p
        bne f1
        inc p+1
f1:     rts
left:   .byte 0
script: .byte 2, 1, 50, 2, 6, 50, 1, <tail, >tail
        .fill 16, $ee
tail:   .byte 2, 0, 100, 1, <script, >script
