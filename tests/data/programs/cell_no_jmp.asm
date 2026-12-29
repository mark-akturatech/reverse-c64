// proposals: `hook` holds a handler address that a loop copies to the vector the program jumps
// through; nothing jumps through `hook` itself, and the indexed copy hides the word
BasicUpstart2(start)
start:  lda #<handler
        sta hook
        lda #>handler
        sta hook+1
        ldx #1
copy:   lda hook,x
        sta vec,x
        dex
        bpl copy
go:     jmp (vec)
handler:
        inc $d020
        rts
hook:   .word 0
vec:    .word 0
