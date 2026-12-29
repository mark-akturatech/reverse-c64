// proposals: one program for the guard cases. `tbla` and `tblb` are two tables with their own
// bounded loops; `text` is read by absolute loads; `orphan` is a routine nothing reaches, behind
// a branch that is always taken and whose fall-through names it; `go` jumps through a vector.
BasicUpstart2(start)
start:  ldx #3
la:     lda tbla,x
        sta $0400,x
        dex
        bpl la
        ldx #3
lb:     lda tblb,x
        sta $0428,x
        dex
        bpl lb
lt:     lda text
lt2:    lda text+11
        jsr sub
        lda #<one
        sta vec
        lda #>one
w1:     sta vec+1
go:     jmp (vec)
sub:    lda start
cm:     cmp vec
        rts
one:    lda #1
br:     bne skip
orphan: inc $d021
skip:   rts
tbla:   .byte 1, 2, 3, 4
tblb:   .byte 5, 6, 7, 8
text:   .text "hello world"
        .byte 0
vec:    .word 0
