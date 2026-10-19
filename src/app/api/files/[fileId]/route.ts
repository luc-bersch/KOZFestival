import { NextResponse } from "next/server";
import { auth } from "@/lib/auth";
import { prisma } from "@/lib/prisma";
import { getFile } from "@/lib/storage";
import { festivalAccessWhere } from "@/lib/festivals/access";

export async function GET(
  _request: Request,
  { params }: { params: Promise<{ fileId: string }> }
) {
  const session = await auth();
  if (!session?.user) {
    return new NextResponse("Unauthorized", { status: 401 });
  }

  const { fileId } = await params;
  const file = await prisma.fileAsset.findFirst({
    where: {
      id: fileId,
      OR: [
        { ownerId: session.user.id },
        { festival: festivalAccessWhere(session.user.id) },
      ],
    },
  });
  if (!file) {
    return new NextResponse("Not found", { status: 404 });
  }

  const buffer = await getFile(file.storageKey);
  return new NextResponse(new Uint8Array(buffer), {
    headers: {
      "Content-Type": file.mimeType,
      "Content-Disposition": `inline; filename="${encodeURIComponent(file.filename)}"`,
    },
  });
}
