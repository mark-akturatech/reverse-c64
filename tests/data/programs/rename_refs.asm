// Names in one render (ai-data, owner review): `flash` is referenced by a JSR, by an immediate
// lo/hi pair stored to the pointer an indirect jump uses, and by a word table of handlers read
// with one index into the same jump; renaming it must change every operand that names it and
// the prose, in one render. The table is one object of `.word` entries (data-static-faults).
BasicUpstart2(start)
start:  jsr flash
        lda #<flash
        sta $fd
        lda #>flash
        sta $fe
        jsr go
        lda $c100
        asl
        tay
        lda handlers,y
        sta $fd
        lda handlers+1,y
        sta $fe
go:     jmp ($00fd)
flash:  inc $d020
        rts
two:    inc $d021
        rts
three:  dec $d020
        rts
handlers:
        .word flash, two, three
